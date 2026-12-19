from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import native_workspace as w
def audit(text,numeric=True):
    return w.references(dict(report=1,bands=[],components=[dict(name='Cell',text=text,editable=False)],
        sources=[dict(name='Архив',columns=[dict(name=k,kind='MsArchiveBindedColumn',link=i,numeric=numeric)
                                             for i,k in enumerate(['Ток','Мощность'],1)])]))
sample=audit('Итог {(Avg(Архив.Ток) - Min(Архив.Ток)) / 2.0 + Max(Архив.Мощность)}')
assert sample['use_count']==3 and not sample['unchecked'] and not sample['issues']
assert [row['signal'] for row in sample['uses']]==[1,1,2]
assert [row['aggregate'] for row in sample['uses']]==['Avg','Min','Max']
assert all(row['arithmetic'] for row in sample['uses'])
assert not audit('{Count(Архив.Ток)}',False)['issue_count']
assert audit('{Архив.Мощность - 2}',False)['issues'][0]['code']=='non_numeric_operand'
assert audit('{Sum(Архив.Ток)}',False)['issues'][0]['code']=='non_numeric_aggregate'
assert audit('{Архив.Ток + Архив.Потерян}')['issues'][0]['code']=='unresolved_reference'
assert audit('{ -Архив.Ток * (Архив.Мощность + 7) }')['use_count']==2
for expr in ['{Avg(Архив.Ток + 2)}','{{Архив.Ток}}','{Архив.Ток','{Архив.Ток + }',
             '{Архив.Ток ** 2}','{Other(Архив.Ток)}','{Архив.Ток.ToString()}','{Архив.Ток(2)}',
             '{Архив.Ток / * 4}','{Архив.Ток + "Архив.Ток"}','{Архив.Ток ++ 2}',
             '{'+('('*25)+'Архив.Ток'+(')'*25)+'}','{'+('Архив.Ток+'*129)+'1}']:
    result=audit(expr)
    assert result['unchecked_count']==1 and not result['uses'],expr
doc=dict(report=1,bands=[],components=[dict(name='Late',text='{D.A}'*201+'{D.B}',editable=False)],
        sources=[dict(name='D',columns=[dict(name=k,kind='MsArchiveBindedColumn',link=i,numeric=True)
                                        for i,k in enumerate(['A','B'],1)])])
late=w.references(doc,columns={'D.B'})
assert late['total_uses']==202 and late['use_count']==1 and late['uses'][0]['signal']==2 and not late['truncated']
print('PASS bounded formula inspection, all operands, unknown calls, nested braces, Unicode and non-numeric operands')
