from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import runtime_online as a

def row(v,t=1000,quality=0):
    return a.point(dict(sourceTime=t,value=v,statusCode=quality),'INT',2000,250)
def signal(*samples):
    return dict(samples=list(samples),state='observed',type='INT')
def proof(*samples,**opts):
    return a.evidence(signal(row(7)),signal(*samples),opts.get('threshold',250))

assert proof(row(1),row(2,1800))['source_freshness']=='fresh'
assert proof(row(1),row(2,1750))['source_freshness']=='fresh'
assert proof(row(1),row(2,1749),row(2,1950))['source_freshness']=='stale'
assert proof(row(1),row(2,1750),row(2,1950))['confirmation_age_ms']==250
assert a.evidence(signal(row(1)),None,200)['source_freshness']=='unknown'
assert a.evidence(signal(row(1,quality=123)),signal(row(1),row(2,1950)),200)['source_freshness']=='unknown'
for events in [(row(1),row(1,1990)),(row(1),row(2,1990,8)),(row(1),row(2,None)),
               (row(1),row(2,2020)),(row(1),row(2,900)),(row(1),row(2,1000)),
               (row(1),row(2,1700),row(0,1900)),(row(3),)]:
    assert proof(*events)['source_freshness']=='unknown'
assert proof(row(1),row(3,1950))['advances']==1
assert proof(row(3,1950))['advances']==0
print('PASS counter progression, no evidence reuse, duplicates, reset, timestamps, quality and clock skew')
