from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_design as d
scale=dict(scaling=True,raw_min=0,raw_max=10000,scaled_min=0,scaled_max=1200)
def sample(scan):
    n=scan%100
    return dict(ScanNo=scan,Raw=100*n,Level=12*n,Fault=n>=50,_packet=['ScanNo','Raw','Level'])
full=[sample(i) for i in range(1,221)]
partial=dict(sample(221),Level=0,_packet=['ScanNo','Raw'])
duplicate=dict(partial,_packet=['ScanNo','Raw','Level','Level'])
result=d.judge_packets(full+[partial,duplicate],scale)
assert result['packets']==222 and result['scans']==result['complete_packets']==220 and result['partial_or_duplicate']==2
for bad in [[partial]*13,[dict(sample(221),Level=0)],[dict(sample(221),Fault=True)],[dict(sample(221),_packet=None)]]:
    try:d.judge_packets(full+bad,scale)
    except d.p.ToolError:pass
    else:raise AssertionError('invalid packet stream accepted')
print('PASS complete packet accounting, too many gaps, wrong full sample, Boolean and missing metadata')
