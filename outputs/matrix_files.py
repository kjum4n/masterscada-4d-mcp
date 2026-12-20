"""Independent, static pivot tables for closed archives. No editor or client needed."""
from io import BytesIO
from pathlib import Path
import os

def tables(s):
    if 'static_pages' in s:
        yield from s['static_pages']
        return
    yield 'Сводка',s['title'],['Оборудование',*s['headers'],'Покрытие'],[
        (r['kind'],[r['caption'],*r['values'],r['coverage']]) for r in s['rows']],s['notes']
    for i,p in enumerate(s['pivots'],1):
        head=['Период',*p['groups'],'Все группы']
        rows=[('machine',[t,*v]) for t,v in zip(p['labels'],p['buckets'],strict=True)]
        rows.append(('total',['Среднее' if p['average'] else 'Итого',*p['totals']]))
        note='Среднее за период рассчитано по оборудованию.' if p['average'] else 'Итоги за период рассчитаны по исходным данным.'
        yield f'Таблица {i}',p['caption'],head,rows,[note,'Прочерк означает отсутствие расчёта. Время указано на начало интервала.']

def lines(s,title,head,rows,notes):
    return [('title',[title]),('time',[s['period']]),('info',[s['source']]),('header',head),
            *rows,('warning',[s['warning']]),*[('info',[n]) for n in notes]]

def style(kind,i):
    if kind in ('title','header','total'):return '213E53','FFFFFF',True
    if kind in ('group','time'):return 'DBEFF2','144B54',True
    if kind=='warning':return 'FFF2DA','794700',True
    return ('F2F7FA' if i%2==0 and kind=='machine' else 'FFFFFF'),'203C50',False

def workbook(s):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.properties import PageSetupProperties
    book=Workbook()
    book.remove(book.active)
    for name,title,head,rows,notes in tables(s):
        ws=book.create_sheet(name)
        ws.freeze_panes='B5'
        ws.sheet_view.showGridLines=False
        ws.sheet_properties.pageSetUpPr=PageSetupProperties(fitToPage=True)
        ws.page_setup.paperSize=ws.PAPERSIZE_A4
        ws.page_setup.fitToWidth=ws.page_setup.fitToHeight=1
        for j in range(1,len(head)+1):
            ws.column_dimensions[get_column_letter(j)].width=39 if j==1 else max(23,min(38,86//(len(head)-1)))
        for i,(kind,values) in enumerate(lines(s,title,head,rows,notes),1):
            fill,color,bold=style(kind,i)
            ws.row_dimensions[i].height={'title':39,'header':38,'info':30,'warning':30}.get(kind,23)
            if len(values)==1:ws.merge_cells(start_row=i,end_row=i,start_column=1,end_column=len(head))
            for j,val in enumerate(values,1):
                cell=ws.cell(i,j,'—' if val is None else val)
                if isinstance(val,str):cell.data_type='s'
                cell.font=Font(name='Arial',size=14 if kind=='title' else 10,color=color,bold=bold)
                cell.fill=PatternFill('solid',fgColor=fill)
                cell.alignment=Alignment(horizontal='left' if j==1 else 'right',vertical='center',
                                         indent=1,wrap_text=kind in ('info','header'),shrink_to_fit=kind not in ('info','header'))
                if isinstance(val,(float,int)):
                    cell.number_format=('#,##0' if type(val) is int else '#,##0.0000') if 'static_pages' in s else '#,##0.000'
                    if s.get('flow') and type(val) is float and (abs(val)>=1e8 or 0<abs(val)<0.0001):
                        cell.number_format='0.00000E+00'
    out=BytesIO()
    book.save(out)
    return out.getvalue()

def document(s):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.colors import HexColor
    for key,file in [('Regular','arial.ttf'),('Strong','arialbd.ttf')]:
        if key not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(key,str(Path(os.environ['WINDIR'])/'Fonts'/file)))
    out=BytesIO()
    sheet=Canvas(out,pagesize=A4,invariant=1)
    sheet.setTitle(s['title'])
    width,height=A4
    span=width-48
    pages=list(tables(s))
    for page,(_,title,head,rows,notes) in enumerate(pages,1):
        left=133 if len(head)==8 and 'static_pages' in s else 182 if 'static_pages' in s else 140 if page==1 else 71
        widths=[left]+[(span-left)/(len(head)-1)]*(len(head)-1)
        y=height-25
        h=min(28,568/len(rows))
        for i,(kind,values) in enumerate(lines(s,title,head,rows,notes),1):
            fill,color,bold=style(kind,i)
            size={'title':15,'info':9,'header':9}.get(kind,10)
            font='Strong' if bold else 'Regular'
            dy={'title':36,'info':18,'header':30,'time':24,'warning':26}.get(kind,h)
            y-=dy
            sheet.setFillColor(HexColor('#'+fill))
            sheet.rect(24,y,span,dy,stroke=0,fill=1)
            sheet.setFillColor(HexColor('#'+color))
            x=24
            for j,v in enumerate(values):
                w=span if len(values)==1 else widths[j]
                txt='—' if v is None else f'{v:,.3f}'.replace(',',' ').replace('.',',') if isinstance(v,(int,float)) else v
                if 'static_pages' in s:
                    if type(v) is int:txt=str(v)
                    elif s.get('flow') and type(v) is float and (abs(v)>=1e8 or 0<abs(v)<0.0001):
                        txt=format(v,'.5g').replace('.',',')
                    elif type(v) is float:txt=f'{v:.4f}'.rstrip('0').rstrip('.').replace('.',',')
                scale=min(size,(w-12)/max(.01,pdfmetrics.stringWidth(txt,font,1)))
                parts=[txt]
                if scale<7 and isinstance(v,str) and kind=='header':
                    cut=min(range(1,len(txt)),key=lambda pos:abs(len(txt)/2-pos)+(0 if txt[pos]==' ' else 4))
                    parts=[txt[:cut].strip(),txt[cut:].strip()]
                    scale=min(size,(w-12)/max(pdfmetrics.stringWidth(t,font,1) for t in parts))
                sheet.setFont(font,scale)
                for k,part in enumerate(parts):
                    yy=y+dy/2-scale*.34+((len(parts)-1)/2-k)*scale*1.14
                    if j:sheet.drawRightString(x+w-6,yy,part)
                    else:sheet.drawString(x+6,yy,part)
                x+=w
        sheet.setFillColor(HexColor('#526E7A'))
        sheet.setFont('Regular',8)
        sheet.drawString(24,18,s['title'])
        sheet.drawRightString(width-24,18,f'{page} / {len(pages)}')
        sheet.showPage()
    sheet.save()
    return out.getvalue()

def create(s):
    return {kind:writer(s) for kind,writer in [('xlsx',workbook),('pdf',document)] if s['format'] in ('both',kind)}
