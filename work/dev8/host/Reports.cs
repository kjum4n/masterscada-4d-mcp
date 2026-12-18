using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Loader;
using System.Text;
using System.Text.Json;
using System.Globalization;
using System.Collections.Generic;
using InSAT.Framework.Core;
using InSAT.Framework.Core.DataModel.Instances;
using InSAT.Framework.Core.DataModel.Types;
using InSAT.Framework.Core.Services.Interfaces;
using InSAT.Framework.Core.Services.Store;
using InSAT.Framework.Core.Services.System;
using MasterSCADA.Scheme.Common;
using MasterSCADA.View.Services;
using InSAT.Framework.Core.Common;
using InSAT.Framework.Core.Services.Item.LinksManagement;
using MasterSCADA.Scheme.Services.ValueType;

using MasterSCADA.Report.Common;
using MasterSCADA.Report.Services.Report;
using Stimulsoft.Base.Drawing;
using Stimulsoft.Report;
using Stimulsoft.Report.Components;
using Stimulsoft.Report.Components.TextFormats;
using Stimulsoft.Report.Dictionary;
using System.Drawing;

record Reading(string label,string unit,string[] source,int? decimals);
record Sheet(string title,string subtitle,Reading[] rows);

record ProofInput(Sheet sheet,JsonElement[] values);
partial class Probe {
    // Build from a clean in-memory report. No project, user templates, archive or live datasource.
    static object PrintSample(ProofInput input){
        var sheet=input.sheet;
        SheetGuard(sheet.rows.Length is >=1 and <=20 && input.values.Length==sheet.rows.Length,"Sample count");
        using var rep=new StiReport();
        rep.CalculationMode=StiCalculationMode.Interpretation;
        var table=new System.Data.DataTable("Переменные");
        var values=new object[sheet.rows.Length];
        for(int i=0;i<values.Length;i++){
            var value=input.values[i];
            values[i]=sheet.rows[i].decimals==null ? (object)value.GetBoolean() : value.GetDouble();
            table.Columns.Add(Field(i),values[i].GetType());
        }
        table.Rows.Add(values);
        rep.RegData(table);
        rep.Dictionary.Synchronize();
        DrawSheet(rep,sheet,true,true);
        var note=new StiText(){Name="SampleNotice",Left=0,Top=26,Width=19,Height=1};
        note.Text.Value="Пробная печать     /     Тестовые значения     /     Без подключения к оборудованию";
        note.Font=new Font("Arial",9);
        note.HorAlignment=StiTextHorAlignment.Center;
        rep.Pages[0].Components.Add(note);
        rep.Render(false);
        SheetGuard(rep.RenderedPages.Count==1,"Expected one printed page");
        var lines=Enumerable.Range(0,values.Length).Select(i=>{
            var text=(StiText)rep.RenderedPages[0].Components["Reading"+Field(i)];
            var s=text.Text.Value;
            SheetGuard(!string.IsNullOrWhiteSpace(s) && !s.Contains('{'),"Unresolved reading");
            Fits(text,s);
            return s;
        }).ToArray();
        using var stream=new MemoryStream();
        rep.ExportDocument(StiExportFormat.Pdf,stream);
        SheetGuard(stream.Length is >0 and <=2097152,"Unexpected PDF size");
        return new {lines,pdf=Convert.ToBase64String(stream.ToArray())};
    }
    static void Fits(StiText cell,string value){
        using var canvas=new Bitmap(1,1);
        using var g=Graphics.FromImage(canvas);
        SheetGuard(g.MeasureString(value,cell.Font).Width*2.54/g.DpiX < cell.Width,"Text too wide: "+cell.Name);
    }
    static void SheetGuard(bool ok,string message){
        if(!ok)throw new Exception("Report: "+message);
    }
    const string SheetMark="MCP.Readings.v1";
    const string ReportType="MasterSCADA.Report";
    static string Field(int i)=>"Value"+(i+1).ToString("D2",CultureInfo.InvariantCulture);
    static string[] PathOf(ItemInstance root, ItemInstance item){
        var path=new List<string>();
        while(item!=null && item.Id!=root.Id && path.Count<33){
            path.Add(item.DisplayName);
            item=item.Parent;
        }
        SheetGuard(item!=null && item.Id==root.Id,"Signal outside the object tree");
        path.Reverse();
        return path.ToArray();
    }
    static ItemInstance VariableSource(ReportService svc,bool create){
        var box=svc.SourcesInstance;
        const string type=ReportType+".VariablesSource";
        if(create && !box.Childs.Any())
            box.ManagementService.InsertChild(TypesManager.Instance.GetItemType(type));
        var vars=box.Childs.Single();
        SheetGuard(vars.ItemType.TypeName==type,"Expected one variable source");
        return vars;
    }

    // Expressions only refer to columns created by the editor, never user-supplied expressions.
    static void DrawSheet(StiReport report,Sheet sheet,bool create,bool write){
        SheetGuard(report.Pages.Count==1 && report.ReportUnit==StiReportUnitType.Centimeters,"Expected one cm page");
        var page=report.Pages[0];
        SheetGuard(Math.Abs(page.Width-19)<.01 && Math.Abs(page.Height-27.7)<.01,"Expected A4 with 1 cm margins");
        var source=report.Dictionary.DataSources[0].Name;
        SheetGuard(System.Text.RegularExpressions.Regex.IsMatch(source,@"^[\p{L}_][\p{L}\d_]*$"),"Unsupported editor source name");
        int count=0;
        void Cell(string key,string value,double x,double y,double width,double height,int size,int shade,
                  bool bold=false,int? decimals=null){
            var cell=create ? new StiText(){Name=key,Left=x,Top=y,Width=width,Height=height} : page.Components[key] as StiText;
            SheetGuard(cell!=null && Math.Abs(cell.Left-x)<.001 && Math.Abs(cell.Top-y)<.001 &&
                  Math.Abs(cell.Width-width)<.001 && Math.Abs(cell.Height-height)<.001,"Modified layout: "+key);
            if(create){
                cell.Font=new Font("Arial",size,bold?FontStyle.Bold:FontStyle.Regular);
                cell.Brush=new StiSolidBrush(Color.FromArgb(shade));
                cell.TextBrush=new StiSolidBrush(Color.FromArgb(25,53,72));
                cell.HorAlignment=StiTextHorAlignment.Center;
                cell.VertAlignment=StiVertAlignment.Center;
                page.Components.Add(cell);
            }
            if(write){
                if(!key.StartsWith("Reading") || key=="ReadingHeader")Fits(cell,value);
                cell.Text.Value=value;
                if(decimals.HasValue)cell.TextFormat=new StiNumberFormatService(){DecimalDigits=decimals.Value,UseLocalSetting=false};
            }
            SheetGuard(cell.Text.Value==value,"Cell mismatch: "+key);
            if(decimals.HasValue)SheetGuard(cell.TextFormat is StiNumberFormatService n && n.DecimalDigits==decimals.Value && !n.UseLocalSetting,"Number format mismatch");
            count++;
        }
        const int white=-1,blue=unchecked((int)0xffd5e9f2),stripe=unchecked((int)0xffeff5f8);
        Cell("Title",sheet.title,0,0,19,1.5,14,blue,true);
        Cell("Subtitle",sheet.subtitle,0,1.5,19,1,10,white);
        void Row(string suffix,double y,string no,string label,string value,string unit,int shade,int? digits=null){
            var header=suffix=="Header";
            Cell("Index"+suffix,no,0,y,1.2,1,10,shade,header);
            Cell("Label"+suffix,label,1.2,y,10,1,10,shade,header);
            Cell("Reading"+suffix,value,11.2,y,4.4,1,10,shade,true,digits);
            Cell("Unit"+suffix,unit,15.6,y,3.4,1,10,shade,header);
        }
        Row("Header",2.5,"№","Показатель","Значение","Ед. изм.",blue);
        for(int i=0;i<sheet.rows.Length;i++){
            var r=sheet.rows[i];
            Row(Field(i),3.5+i,(i+1).ToString(),r.label,"{"+source+"."+Field(i)+"}",r.unit,
                i%2==0?stripe:white,r.decimals);
        }
        Cell("Sign","Оператор ______________________          Подпись __________________",0,4+sheet.rows.Length,19,1.2,10,white);
        SheetGuard(page.Components.Count==count,"Unexpected components");
    }

    static (Sheet sheet,object detail) InspectSheet(ItemInstance root,ItemInstance item,ReportService svc,StiReport rep){
        SheetGuard(rep.ReportDescription==SheetMark && rep.CalculationMode==StiCalculationMode.Interpretation,"Only generated reading sheets can be edited");
        var vars=VariableSource(svc,false);
        var count=vars.Childs.Count();
        SheetGuard(count>=1 && count<=20 && rep.Dictionary.DataSources.Count==1,"Unexpected source count");
        var ds=rep.Dictionary.DataSources[0];
        SheetGuard(ds is MasterSCADA.Report.Common.StimulsoftTypes.Sources.MsVariableSource && ds.Columns.Count==count,"Expected variable dictionary");
        var page=rep.Pages[0];
        string TextAt(string key)=>((StiText)page.Components[key]).Text.Value??"";
        var rows=new List<Reading>();
        var bindings=new List<object>();
        for(int i=0;i<count;i++){
            var key=Field(i);
            var c=Find(vars,key,ReportType+".SourceColumn");
            var p=Providers(c).Single();
            var path=PathOf(root,p);
            SheetGuard(Signal(root,path).Id==p.Id && ReportHlp.GetLinkedItem(c)?.Id==p.Id &&
                 p.FollowLink(SchemeLinks.ReadValue,LinkDirection.Backward).Any(x=>x.Id==c.Id),"Broken variable link");
            var col=ds.Columns[key] as MasterSCADA.Report.Common.StimulsoftTypes.Columns.MsVariableColumn;
            SheetGuard(col!=null && ReportHlp.GetLinkedItem(col)?.Id==p.Id,"Dictionary link mismatch: "+key);
            var val=p.GetService<ValueTypeService>();
            var type=val.ValueTypeString;
            var fmt=((StiText)page.Components["Reading"+key]).TextFormat as StiNumberFormatService;
            rows.Add(new Reading(TextAt("Label"+key),TextAt("Unit"+key),path,fmt?.DecimalDigits));
            bindings.Add(new {column=key,column_id=c.Id,parameter_id=p.Id,source=path,type,
                initial=Canonical(type,val.ValueString),expression=TextAt("Reading"+key)});
        }
        var sheet=new Sheet(TextAt("Title"),TextAt("Subtitle"),rows.ToArray());
        DrawSheet(rep,sheet,false,false);
        return (sheet,new {name=item.DisplayName,id=item.Id,kind=ReportType,sheet,bindings,cells=page.Components.Count});
    }

    static (object,bool) ReportStep(ItemInstance root,Step step,bool verify){
        var owner=Resolve(root,step.parent);
        SheetGuard(owner.ItemType.TypeName==Obj,"Expected local object");
        var folder=owner.FindChildByRefNameSimple("Resources")?.FindChildByRefNameSimple("Reports");
        if(step.op=="report_list"){
            var list=new List<object>();
            if(folder!=null)foreach(var child in folder.Childs.Where(i=>i.ItemType.TypeName==ReportType).Take(101))
                list.Add(new {id=child.Id,name=child.DisplayName,sources=child.GetService<ReportService>().SourcesInstance.Childs.Take(40)
                    .Select(s=>new {name=s.DisplayName,kind=s.ItemType.TypeName,columns=s.Childs.Count()}).ToArray()});
            return (new {items=list.Take(100).ToArray(),truncated=list.Count>100},false);
        }
        var item=folder==null?null:Find(folder,step.name,ReportType);
        bool create=item==null;
        SheetGuard(!create || (!verify && step.op=="report"),"Report not found");
        using var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("MCP reading sheet");
        if(create){
            item=owner.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(ReportType));
            item.DisplayName=step.name;
        }
        SheetGuard(item.Parent.Parent.Parent.Id==owner.Id && item.DisplayName==step.name,"Unexpected report path");
        var svc=item.GetService<ReportService>();
        StiReport rep;
        Sheet old=null;
        var sheet=step.sheet;
        if(!create){
            rep=ReportHlp.LoadAndInit(item);
            var prior=InspectSheet(root,item,svc,rep);
            old=prior.sheet;
            if(step.op=="report_read" || JsonSerializer.Serialize(old)==JsonSerializer.Serialize(sheet))
                return (new {action="unchanged",report=prior.detail},false);
            SheetGuard(!verify,"Report changed after saving");
            SheetGuard(old.rows.Length==sheet.rows.Length && old.rows.Zip(sheet.rows).All(t=>t.First.source.SequenceEqual(t.Second.source)),
                "Use a new name to change the list of sources");
        }else{
            _=svc.Report;
            var vars=VariableSource(svc,true);
            for(int i=0;i<sheet.rows.Length;i++){
                var p=Signal(root,sheet.rows[i].source);
                var c=vars.ManagementService.InsertChild(TypesManager.Instance.GetItemType(ReportType+".SourceColumn"));
                c.DisplayName=Field(i);
                c.GetService<LinksManagementService>().SetLink(SchemeLinks.ReadValue,p,LinkDirection.Forward);
            }
            SheetGuard(svc.ExecuteCommand("TreeToReport",null) is true,"Dictionary sync failed");
            rep=svc.Report;
            rep.ReportDescription=SheetMark;
            rep.CalculationMode=StiCalculationMode.Interpretation;
        }
        for(int i=0;i<sheet.rows.Length;i++){
            var r=sheet.rows[i];
            var type=Signal(root,r.source).GetService<ValueTypeService>().ValueTypeString;
            SheetGuard(type switch {
                "BOOL"=>r.decimals==null,
                "REAL" or "LREAL"=>r.decimals is >=0 and <=6,
                "INT" or "DINT" or "DWORD"=>r.decimals==0,
                _=>false},"Unsupported signal or precision at row "+(i+1)+" ("+type+")");
        }
        DrawSheet(rep,sheet,create,true);
        ReportHlp.Save(rep,item);
        var after=InspectSheet(root,item,svc,ReportHlp.LoadAndInit(item));
        SheetGuard(JsonSerializer.Serialize(sheet)==JsonSerializer.Serialize(after.sheet),"Saved sheet mismatch");
        tx.Commit();
        return (new {action=create?"create":"update",previous=old,report=after.detail},true);
    }
}
