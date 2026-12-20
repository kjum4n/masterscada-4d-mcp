"""Consistency and coverage of supplied Boolean examples. No editor or file access."""
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from mcp.server.mcpserver.exceptions import ToolError

class Model(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)

class Example(Model):
    inputs:dict[str,StrictBool]=Field(min_length=1,max_length=5)
    previous:StrictBool|None=None
    expected:StrictBool
    prepare_scan:StrictInt|None=None
    check_scan:StrictInt|None=None

class Rule(Model):
    label:str=Field(min_length=1,max_length=60)
    inputs:dict[str,StrictBool]=Field(default_factory=dict,max_length=5)
    previous:StrictBool|None=None
    expected:StrictBool

def require(ok,reason):
    if not ok:raise ToolError('Table: '+reason)

def review(rows,rules):
    require(1<=len(rules)<=32 and 1<=len(rows)<=32,'use 1..32 rules and 1..32 examples')
    pins=set(rows[0].inputs)
    require(all(0<len(k)<=48 and k.isprintable() and k==k.strip() for k in pins),'plain input names required')
    memory=rows[0].previous is not None
    require(len(rows)==2**(len(pins)+int(memory)),'supply the complete Boolean table')
    require(all(set(x.inputs)==pins and (x.previous is not None)==memory for x in rows),'inconsistent columns')
    keys={(frozenset(x.inputs.items()),x.previous) for x in rows}
    require(len(keys)==len(rows),'duplicate table row')
    require(len({x.label.casefold() for x in rules})==len(rules),'unique rule names required')
    for rule in rules:
        require(rule.label.isprintable() and rule.label==rule.label.strip(),'plain rule names required')
        require(set(rule.inputs)<=pins and (memory or rule.previous is None),'unknown condition')
    totals=[dict(label=r.label,matched=0,exclusive=0,disagreements=0) for r in rules]
    conflicts=[]
    uncovered=[]
    violations=[]
    for index,row in enumerate(rows,1):
        selected=[i for i,r in enumerate(rules) if (r.previous is None or r.previous==row.previous)
                  and all(row.inputs[k]==v for k,v in r.inputs.items())]
        for i in selected:
            totals[i]['matched']+=1
            totals[i]['exclusive']+=int(len(selected)==1)
            totals[i]['disagreements']+=int(rules[i].expected!=row.expected)
        if not selected:uncovered.append(index)
        elif len({rules[i].expected for i in selected})>1:
            conflicts.append(dict(row=index,rules=[i+1 for i in selected]))
        elif rules[selected[0]].expected!=row.expected:
            violations.append(dict(row=index,rules=[i+1 for i in selected]))
    return dict(rows=len(rows),covered=len(rows)-len(uncovered),complete=not uncovered,consistent=not conflicts,
                passed=not (conflicts or uncovered or violations),rules=totals,uncovered=uncovered,
                conflicts=conflicts,violations=violations,
                scope='Supplied table only. Rows and rules start at one. No project access or execution.')
