"""Directed threshold edges, hysteresis boundaries and broken archive evidence."""
from client import entry
import sys
sys.path.insert(0,str(entry.parent))
import event_history as h
def review(values,op=1,side='high',hyst=1,gaps=None,broken=None,extra=None,step=10000):
    rule=h.ThresholdRule(archive_alarm=1,archive_id=2,direction=side,threshold=5,hysteresis=hyst,
                         max_gap_ms=2,radius_ms=10)
    records=[]
    for i,v in enumerate(values):
        row=(step*i,v,0 if i!=broken else 0x00A80000)
        records.append(row)
        if i==extra:records.append(row)
    return h.threshold_edges(records,gaps or [],20000,op,rule)
def status(*args,**kw):return review(*args,**kw)['status']
assert status([3,4,5])=='observed'
assert status([4,5])=='not_observed'
assert status([5,4],2)=='not_observed'
assert status([5,4,3],2)=='observed'
assert status([7,6,5],side='low')=='observed'
assert status([5,6,7],2,'low')=='observed'
assert status([7,6],2,'low')=='not_observed'
assert status([0,1,0,1,0],hyst=0)=='not_observed'
assert status([3,5,3,5])=='multiple'
assert status([3,4,5],broken=1)=='incomplete'
assert status([3,4,5],extra=1)=='incomplete'
assert status([3,4,5],gaps=[(11000,12000)])=='incomplete'
assert status([3,4,5],step=20001)=='incomplete'
assert status([3,4,5],step=20000)=='observed'
assert status([3,float('nan'),5])=='incomplete'
assert review([0,3,5])['intervals']==[dict(before=3,after=5,from_ms=-1,to_ms=0)]
print('PASS activation, clearance, inverted direction, hysteresis, missing samples, duplicates and gap bounds')
