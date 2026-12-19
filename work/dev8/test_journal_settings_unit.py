"""Local journal mode and visibility checks without MasterSCADA."""
from pathlib import Path
import sys,asyncio
from client import connect
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d

def row(**values):
    return dict(kind='journal',template='test',id=1,values=values,locked=[])
def check(r,mode='archive'):
    return d.journal_review([r],mode)['items'][0]
def reject(func):
    try:func()
    except d.p.ToolError:return
    raise AssertionError('unsafe input')
def edit(**fields):
    d.validate(d.Batch(items=[dict(id=1,kind='journal',fields=fields)]))

flags=dict(use_archive=True,global_scope=False,time_filter=True,object_override_present=False,show_list=True)
r=check(row(**flags))
assert r['configured_scope']=='owner_subtree' and r['archive_mode']=='archive' and not r['issues'] and r['time_filter']
assert check(row(**flags),'current')['issues']==['mode_mismatch']
obj=check(row(**dict(flags,object_override_present=True)))
assert obj['configured_scope']=='object_override'
mixed=check(row(**dict(flags,object_override_present=True,global_scope=True)))
assert mixed['configured_scope']=='node' and 'global_and_object' in mixed['issues']
assert check(row())['issues']==['mode_unresolved','scope_unresolved','list_visibility_unresolved']
assert check(row(**dict(flags,show_list=False)))['issues']==['message_list_hidden']
assert check(dict(row(**flags),locked=['show_list']))['issues']==['list_visibility_unresolved']
reject(lambda:check(dict(row(),kind='graphic')))
for key in ['show_list','autoscroll','show_tree','show_selection','show_scrollbar']:
    edit(**{key:False})
    reject(lambda:edit(**{key:0}))
for key in ['object_override_present','global_scope','use_archive','time_filter','acknowledge']:
    reject(lambda:edit(**{key:True}))
async def main():
    async with connect(profile='review') as (_,call):
        await call('native_journal_review',expected_revision='x',ids=[1,1],error='duplicate')
    async with connect(profile='design') as (_,call):
        await call('native_design_plan',expected_revision='x',batch=dict(items=[
            dict(id=1,kind='journal',fields=dict(use_archive=False))]),error='unsupported design field')
    print('PASS journal scopes, mode mismatch, unresolved fields, hidden list, display-only changes and stdio')
if __name__=='__main__':asyncio.run(main())
