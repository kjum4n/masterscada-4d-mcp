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

using Params=MasterSCADA.Report.Common.StimulsoftTypes.Parameters.MsParameterBase;
using ArchiveColumn=MasterSCADA.Report.Common.StimulsoftTypes.Columns.MsArchiveBindedColumn;

record Measure(string label,string unit,string op,string method,int seconds);
record Machine(string group,string name,long[] ids);
record TableSpec(string name,string title,string start,string end,string kind,Measure[] measures,Machine[] rows,bool test_arithmetic=false);
record MatrixRequest(long anchor,TableSpec spec,bool verify,bool object_signals=false);
partial class Probe {
    static string KeyAt(int i)=>"Point"+(i+1).ToString("D2",CultureInfo.InvariantCulture);
    static (object,bool) MatrixRoot(ItemInstance root,MatrixRequest query){
        ItemInstance Get(long id)=>root.ProjectInstance.ItemById(id,RequestMode.WaitRequest);
        var anchor=Get(query.anchor);
        if(query.object_signals){
            var tree=root.FindChildByRefNameSimple("ObjectRoot");
            SheetGuard(anchor!=null && anchor.ItemType.TypeName==Obj && LocalOwner(anchor,tree),"expected local report owner");
            var points=new List<ItemInstance>();
            var sources=new List<object>();
            foreach(var row in query.spec.rows){
                long? machine=null;
                foreach(var id in row.ids){
                    var signal=Get(id);
                    SheetGuard(signal!=null && signal.ItemType.TypeName==Attr,"expected object parameter");
                    var parent=signal.Parent;
                    SheetGuard(parent.Id==anchor.Id || (parent.Parent?.Id==anchor.Id &&
                        (parent.ItemType.TypeName==InstanceType || (parent.ItemType.TypeName==Obj && LocalOwner(parent,tree)))),
                        "signal outside selected station");
                    machine??=parent.Id;
                    SheetGuard(parent.Id==machine,"mixed equipment in one matrix row");
                    var kind=signal.GetService<ValueTypeService>()?.ValueTypeString;
                    SheetGuard(kind is "REAL" or "LREAL" or "INT" or "DINT" or "LINT" or "DWORD","numeric source required");
                    var svc=signal.GetService<InSAT.Framework.Core.Services.Item.ScaleType.ScaleTypeService>();
                    var value=signal.GetPropertyValue("MasterSCADA.Var.Historizing");
                    sources.Add(new{id=signal.Id,name=signal.DisplayName,type=kind,owner=parent.Id,owner_name=parent.DisplayName,
                                    enabled=value is bool flag?(bool?)flag:null,archive_template=svc?.ArchiveTemplateType?.Id});
                    points.Add(signal);
                }
            }
            SheetGuard(points.Select(x=>x.Id).Distinct().Count()==points.Count,"duplicate signal");
            var (written,added)=MatrixReport(anchor,query.spec,points.ToArray(),query.verify);
            return (new{matrix=written,sources},added);
        }
        SheetGuard(anchor?.ItemType.TypeName==ReportType && anchor.Parent.ItemType.TypeName=="MasterSCADA.Reports","select object report");
        var owner=anchor.Parent.Parent.Parent;
        SheetGuard(owner.ItemType.TypeName==Obj,"expected report owner");
        var providers=query.spec.rows.SelectMany(row=>row.ids).Select(id=>{
            var column=Get(id);
            SheetGuard(column?.ItemType.TypeName==ReportType+".ArchiveSourceColumn" &&
                column.Parent.Parent.ItemType.TypeName==ReportType+".ArchiveSource" &&
                column.Parent.Parent.Parent.Parent.ItemType.TypeName==ReportType,"select real archive source columns");
            var p=Providers(column).Single();
            SheetGuard(p.GetService<ValueTypeService>()?.ValueTypeString is "REAL" or "LREAL" or "INT" or "DINT" or "LINT" or "DWORD","numeric source required");
            return p;
        }).ToArray();
        SheetGuard(providers.Select(p=>p.Id).Distinct().Count()==providers.Length,"duplicate parameter");
        return MatrixReport(owner,query.spec,providers,query.verify);
    }

    static (object,bool) MatrixReport(ItemInstance owner,TableSpec spec,ItemInstance[] signals,bool verify,bool arithmetic=false){
        var folder=owner.FindChildByRefNameSimple("Resources")?.FindChildByRefNameSimple("Reports");
        var item=folder==null?null:Find(folder,spec.name,ReportType);
        bool create=item==null;
        SheetGuard(!verify || !create,"matrix missing");
        using var tx=create?owner.ProjectInstance.ActionManager.CreateTransaction("MCP archive matrix"):null;
        if(create){
            item=owner.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(ReportType));
            item.DisplayName=spec.name;
        }
        SheetGuard(item.Parent.Parent.Parent.Id==owner.Id && item.DisplayName==spec.name,"matrix parent");
        var svc=item.GetService<ReportService>();
        if(create)_=svc.Report;
        var types=TypesManager.Instance;
        var source=create?svc.SourcesInstance.ManagementService.InsertChild(types.GetItemType(ReportType+".ArchiveSource")):svc.SourcesInstance.Childs.Single();
        if(create)source.DisplayName="Readings";
        SheetGuard(source.DisplayName=="Readings" && source.ItemType.TypeName==ReportType+".ArchiveSource","unexpected archive source");
        void Prop(ItemInstance it,string name,object value){
            if(create)it.SetProperty(name,value);
            SheetGuard(Equals(it.GetPropertyValue(name),value),"setting "+name+" expected "+value+" got "+it.GetPropertyValue(name));
        }
        Prop(source,"MasterSCADA.ArchiveSource.GenerateValuesType",GenerateValueType.Periodic);
        Prop(source,"MasterSCADA.ArchiveSource.IntervalUnit",spec.kind=="month"?IntervalUnitType.Day:IntervalUnitType.Hour);
        Prop(source,"MasterSCADA.ArchiveSource.ConvertBadValuesToNull",true);
        var columns=source.Childs.Single(x=>x.ItemType.TypeName==ReportType+".ArchiveColumnsNode");
        var ids=new List<long>();
        var metrics=spec.measures;
        for(int i=0;i<signals.Length;i++){
            var p=signals[i];
            var col=create?columns.ManagementService.InsertChild(types.GetItemType(ReportType+".ArchiveSourceColumn")):
                Find(columns,KeyAt(i),ReportType+".ArchiveSourceColumn");
            if(create){
                col.DisplayName=KeyAt(i);
                col.GetService<LinksManagementService>().SetLink(SchemeLinks.ReadValue,p,LinkDirection.Forward);
            }
            var m=metrics[i%metrics.Length];
            var agg=m.op switch {
                "flow"=>AggregateType.Integral,"mean"=>AggregateType.Average,"counter"=>AggregateType.Delta,
                "sum"=>AggregateType.Sum,_=>throw new Exception("unsupported aggregate")
            };
            const string prefix="MasterSCADA.ArchiveSourceColumn.";
            Prop(col,prefix+"AggregateDataType",agg);
            if(m.op=="flow"){
                Prop(col,prefix+"IntegrationMethod",m.method=="linear"?IntegrationMethodType.Trapezium:IntegrationMethodType.LeftRectangle);
                Prop(col,prefix+"ProcessingParameter",(double)m.seconds);
            }
            SheetGuard(Providers(col).Single().Id==p.Id && ReportHlp.GetLinkedItem(col)?.Id==p.Id,"broken archive link");
            ids.Add(col.Id);
        }
        if(create)SheetGuard(svc.ExecuteCommand("TreeToReport",null) is true,"archive sync");
        var rep=create?svc.Report:ReportHlp.LoadAndInit(item);
        var ds=rep.Dictionary.DataSources["Readings"];
        SheetGuard(ds!=null && ds.Columns.Count==signals.Length+1 && columns.Childs.Count()==signals.Length,"matrix size");
        for(int i=0;i<signals.Length;i++)
            SheetGuard(ds.Columns[KeyAt(i)] is ArchiveColumn c && ReportHlp.GetLinkedItem(c)?.Id==signals[i].Id,"wrong archive reference");
        void Bound(string key,string value){
            var p=ds.Parameters.Cast<Params>().Single(a=>a.NameInternal==key);
            if(create)p.Expression=value;
            SheetGuard(p.Expression==value,"interval mismatch");
        }
        Bound("startTime",TimeExpression(spec.start));Bound("endTime",TimeExpression(spec.end));Bound("resampleInterval","1");
        SheetLayout(rep,spec,ds.Columns[0].Name,create,arithmetic);
        if(create){ReportHlp.Save(rep,item);tx.Commit();}
        return (new {report=item.Id,columns=ids,parameters=signals.Select(p=>p.Id).ToArray(),spec},create);
    }
    static void SheetLayout(StiReport rep,TableSpec spec,string time,bool create,bool arithmetic){
        var page=rep.Pages[0];
        var marker="MCP.Matrix.v1";
        if(create){rep.ReportDescription=marker;rep.CalculationMode=StiCalculationMode.Interpretation;}
        SheetGuard(rep.ReportDescription==marker && rep.Pages.Count==1 && rep.CalculationMode==StiCalculationMode.Interpretation,"matrix name conflict");
        StiBand Band(string name,double height,StiBand b){
            if(!create)return (StiBand)page.Components[name];
            b.Name=name;b.Height=height;b.Width=19;
            page.Components.Add(b);
            return b;
        }
        int count=0;
        void TextCell(StiBand band,string text,double left,double top,double width,double height,bool bold=false,int size=9){
            var name="Entry"+(++count);
            if(create){
                var c=new StiText(){Name=name,Left=left,Top=top,Width=width,Height=height,
                    Font=new Font("Arial",size,bold?FontStyle.Bold:FontStyle.Regular),
                    HorAlignment=StiTextHorAlignment.Center,VertAlignment=StiVertAlignment.Center};
                c.Text.Value=text;
                if(bold)c.Brush=new StiSolidBrush(Color.FromArgb(216,232,242));
                if(!text.Contains('{'))Fits(c,text);
                band.Components.Add(c);
            }
            var saved=(StiText)band.Components[name];
            SheetGuard(saved.Text.Value==text && Math.Abs(saved.Width-width)<.02,"layout mismatch at "+name);
        }
        var h=Band("Head",3.3,new StiHeaderBand());
        TextCell(h,spec.title,0,0,19,.9,true,12);
        TextCell(h,spec.start.Replace('T',' ')+"   —   "+spec.end.Replace('T',' '),0,.9,19,.8);
        TextCell(h,"Интервал",0,1.7,3.8,1.6,true);
        var band=(StiDataBand)Band("Log",.7,new StiDataBand());
        if(create)band.DataSourceName="Readings";
        SheetGuard(band.DataSourceName=="Readings","matrix data source");
        TextCell(band,"{Readings."+time+"}",0,0,3.8,.7,false,8);
        int m=spec.measures.Length;
        double each=15.2/spec.rows.Length;
        var summary=Band("Totals",.8*(spec.rows.Length+1+spec.rows.Select(r=>r.group).Distinct().Count()),new StiReportSummaryBand());
        TextCell(summary,"Группа / оборудование",0,0,6,.8,true);
        string Caption(Measure v)=>v.label+(v.unit==""?"":" ("+v.unit+")");
        for(int j=0;j<m;j++)TextCell(summary,Caption(spec.measures[j]),6+j*13.0/m,0,13.0/m,.8,true);
        int line=0;
        string prev=null;
        for(int i=0;i<spec.rows.Length;i++){
            var row=spec.rows[i];
            if(row.group!=prev){prev=row.group;TextCell(summary,row.group,0,.8*(++line),19,.8,true);}
            TextCell(summary,row.name,0,.8*(++line),6,.8);
            TextCell(h,row.name,3.8+i*each,1.7,each,.8,true);
            for(int j=0;j<m;j++){
                var measure=spec.measures[j];
                var id=KeyAt(i*m+j);
                var x=3.8+i*each+j*each/m;
                TextCell(h,measure.label,x,2.5,each/m,.8,false,8);
                TextCell(band,"{Readings."+id+"}",x,0,each/m,.7,false,8);
                string f=measure.op=="mean"?"Avg":"Sum";
                string formula=arithmetic && i==0 && j==0
                    ? "{(Avg(Readings.Point01) - Avg(Readings.Point02)) / 2}"
                    : "{"+f+"(Readings."+id+")}";
                TextCell(summary,formula,6+j*13.0/m,.8*line,13.0/m,.8);
            }
        }
        SheetGuard(page.Components.Count==3 && h.Components.Count+band.Components.Count+summary.Components.Count==count,"unexpected matrix elements");
    }

    static (object,bool) MatrixTest(ItemInstance root,TableSpec spec,bool verify){
        var owner=Resolve(root,new[]{"MatrixBench"});
        var template=Library(root,"MainLibrary","ArchiveTemplates").Childs.First(x=>x.ItemType.TypeName=="MasterSCADA.ArchiveTemplate");
        var signals=Enumerable.Range(0,spec.measures.Length*spec.rows.Length)
            .Select(i=>Signal(root,new[]{"MatrixBench",KeyAt(i)})).ToArray();
        foreach(var signal in signals){
            var svc=signal.GetService<InSAT.Framework.Core.Services.Item.ScaleType.ScaleTypeService>();
            if(!verify){
                using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Archive synthetic channel");
                svc.ArchiveTemplateType=template;
                signal.SetProperty("MasterSCADA.Var.Historizing",true);
                tx.Commit();
            }
            SheetGuard(Convert.ToBoolean(signal.GetPropertyValue("MasterSCADA.Var.Historizing")) && svc.ArchiveTemplateType?.Id==template.Id,"archiving disabled");
        }
        var (actual,a)=MatrixReport(owner,spec,signals,verify,spec.test_arithmetic && signals.Length>=2);
        var flowSpec=spec with {name=spec.name=="IntegrationTest"?"RateTest":"IntegrationTest",title="Проверка интеграла",
            measures=spec.measures.Select((_,i)=>new Measure("Q"+(i+1),"м³","flow",i%2==0?"linear":"step",3600)).ToArray()};
        var (control,b)=MatrixReport(owner,flowSpec,signals,verify);
        return (new {actual,control},a||b);
    }
}
