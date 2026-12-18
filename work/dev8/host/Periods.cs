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

using Stimulsoft.Report.Chart;
record PeriodDef(string name,string title,string unit,string kind,string start,string end,string metric);
record PeriodRequest(long report,long column,PeriodDef[] forms,bool verify);
partial class Probe {
    static (object,bool) PeriodRoot(ItemInstance root,PeriodRequest req){
        var report=root.ProjectInstance.ItemById(req.report,RequestMode.WaitRequest);
        SheetGuard(report?.ItemType.TypeName==ReportType,"select report ID");
        var path=new List<string>();
        for(var it=report;it!=null && path.Count<32;it=it.Parent)path.Add(it.DisplayName);
        var signals=new List<object>();
        ItemInstance selected=null;
        foreach(var arc in report.GetService<ReportService>().SourcesInstance.Childs.Where(i=>i.ItemType.TypeName==ReportType+".ArchiveSource")){
            foreach(var col in arc.Childs.Where(x=>x.ItemType.TypeName==ReportType+".ArchiveColumnsNode").SelectMany(x=>x.Childs)){
                var p=Providers(col).SingleOrDefault();
                if(col.Id==req.column)selected=p;
                if(signals.Count<128)signals.Add(new {column=col.Id,name=col.DisplayName,source=arc.DisplayName,id=p?.Id,
                    kind=p?.ItemType.TypeName,type=p?.GetService<ValueTypeService>()?.ValueTypeString});
            }
        }
        if(req.forms==null)return (new {report=report.Id,path,signals},false);
        SheetGuard(selected!=null && selected.GetService<ValueTypeService>().ValueTypeString is "INT" or "DINT" or "DWORD" or "LINT" or "REAL" or "LREAL","select a numeric archive column");
        var owner=report.Parent.Parent.Parent;
        SheetGuard(owner.ItemType.TypeName==Obj && report.Parent.ItemType.TypeName=="MasterSCADA.Reports","object reports only");
        var result=new List<object>();
        var added=new List<string>();
        using var tx=req.verify?null:root.ProjectInstance.ActionManager.CreateTransaction("MCP period reports");
        foreach(var spec in req.forms){
            var item=Find(report.Parent,spec.name,ReportType);
            bool create=item==null;
            if(create){
                SheetGuard(!req.verify,"Missing report");
                item=owner.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(ReportType));
                item.DisplayName=spec.name;
                added.Add(spec.name);
            }
            SheetGuard(item.Parent.Id==report.Parent.Id && item.DisplayName==spec.name,"Report owner");
            var binding=BindHistory(item,selected,spec,create);
            result.Add(binding);
        }
        if(added.Count>0)tx.Commit();
        return (new {reports=result,added,source=selected.Id},added.Count>0);
    }

    static string TimeExpression(string value){
        var d=DateTime.ParseExact(value,"yyyy-MM-ddTHH:mm:ss",CultureInfo.InvariantCulture);
        return FormattableString.Invariant($"new DateTime({d.Year}, {d.Month}, {d.Day}, {d.Hour}, {d.Minute}, {d.Second})");
    }
    static object BindHistory(ItemInstance item,ItemInstance signal,PeriodDef spec,bool write){
        var svc=item.GetService<ReportService>();
        string marker="MCP.Period.1."+spec.kind+"."+spec.metric;
        if(write){
            _=svc.Report;
            var arc=svc.SourcesInstance.ManagementService.InsertChild(TypesManager.Instance.GetItemType(ReportType+".ArchiveSource"));
            arc.DisplayName="History";
            var box=arc.Childs.Single(i=>i.ItemType.TypeName==ReportType+".ArchiveColumnsNode");
            var col=box.ManagementService.InsertChild(TypesManager.Instance.GetItemType(ReportType+".ArchiveSourceColumn"));
            col.DisplayName="Reading";
            col.GetService<LinksManagementService>().SetLink(SchemeLinks.ReadValue,signal,LinkDirection.Forward);
            SheetGuard(svc.ExecuteCommand("TreeToReport",null) is true,"Archive synchronization failed");
        }
        var rep=write?svc.Report:ReportHlp.LoadAndInit(item);
        var src=svc.SourcesInstance.Childs.Single();
        var column=src.Childs.Single(i=>i.ItemType.TypeName==ReportType+".ArchiveColumnsNode").Childs.Single();
        SheetGuard(Providers(column).Single().Id==signal.Id && src.DisplayName=="History","Unexpected archive link");
        var ds=rep.Dictionary.DataSources["History"];
        SheetGuard(ds is MasterSCADA.Report.Common.StimulsoftTypes.Sources.MsArchiveSource && ds.Columns.Count==2 &&
            ds.Columns["Reading"] is MasterSCADA.Report.Common.StimulsoftTypes.Columns.MsArchiveBindedColumn ac &&
            ReportHlp.GetLinkedItem(ac)?.Id==signal.Id,"Dictionary archive binding");
        void SetTime(string key,string value){
            var par=ds.Parameters.Cast<MasterSCADA.Report.Common.StimulsoftTypes.Parameters.MsParameterBase>().Single(p=>p.NameInternal==key);
            var expr=TimeExpression(value);
            if(write)par.Expression=expr;
            SheetGuard(par.Expression==expr,"Date interval mismatch");
        }
        SetTime("startTime",spec.start);SetTime("endTime",spec.end);
        var page=rep.Pages[0];
        var date=ds.Columns[0].Name;
        var period=spec.start.Replace("T"," ")+"    —    "+spec.end.Replace("T"," ");
        var label=spec.title+(spec.unit==""?"":" ("+spec.unit+")");
        var total=spec.metric switch {
            "sum"=> "Сумма    {Sum(History.Reading)}",
            "mean"=>"Среднее    {Avg(History.Reading)}",
            "counter"=>"Разность показаний    {Last(History.Reading) - First(History.Reading)}",
            _=>throw new Exception("metric")};
        if(write){
            ComposePeriod(rep,spec,date,marker);
            ReportHlp.Save(rep,item);
        }
        SheetGuard(rep.ReportDescription==marker && rep.Pages.Count==1 && page.Components.Count==3,"Report name conflict");
        var heading=(StiHeaderBand)page.Components["Heading"];
        var samples=(StiDataBand)page.Components["Samples"];
        var summary=(StiReportSummaryBand)page.Components["Summary"];
        var trend=(StiChart)summary.Components["Trend"];
        SheetGuard(((StiText)heading.Components["Caption"]).Text.Value==label &&
            ((StiText)heading.Components["Interval"]).Text.Value==period &&
            ((StiText)summary.Components["Total"]).Text.Value==total &&
            ((StiText)samples.Components["NumberCell"]).Text.Value=="{History.Reading}" &&
            ((StiText)samples.Components["TimeCell"]).Text.Value=="{History."+date+"}" &&
            samples.DataSourceName=="History" && trend.DataSourceName=="History" && trend.Series.Count==1 &&
            ((StiLineSeries)trend.Series[0]).ValueDataColumn=="History.Reading" && ((StiLineSeries)trend.Series[0]).ArgumentDataColumn=="History."+date,"Report content mismatch");
        return new {id=item.Id,column=column.Id,parameter=signal.Id,spec,chart="line",archive=ds.Name};
    }

    static object CheckSums(double[] values){
        SheetGuard(values.Length is >=2 and <=1000,"sample count");
        var rows=new List<object>();
        foreach(var metric in new[]{"sum","mean","counter"}){
            using var rep=new StiReport();
            var t=new System.Data.DataTable("History");
            t.Columns.Add("Время",typeof(DateTime));
            t.Columns.Add("Reading",typeof(double));
            for(int j=0;j<values.Length;j++)t.Rows.Add(new DateTime(2024,1,1).AddSeconds(j),values[j]);
            rep.RegData(t);rep.Dictionary.Synchronize();
            var spec=new PeriodDef("Proof","Контроль","ед.","day","2024-01-01T00:00:00","2024-01-02T00:00:00",metric);
            ComposePeriod(rep,spec,"Время","proof");
            rep.Render(false);
            var texts=rep.RenderedPages.Cast<StiPage>().SelectMany(p=>p.Components.OfType<StiText>()).ToArray();
            var line=texts.Single(x=>x.Name=="Total").Text.Value;
            var actual=double.Parse(line.Split(' ',StringSplitOptions.RemoveEmptyEntries).Last().Replace(',','.'),CultureInfo.InvariantCulture);
            double expected=metric=="sum"?values.Sum():metric=="mean"?values.Average():values.Last()-values.First();
            SheetGuard(Math.Abs(actual-expected)<.00001 && texts.Count(x=>x.Name=="NumberCell")==values.Length,"Summary "+line);
            rows.Add(new {metric,actual,points=values.Length,pages=rep.RenderedPages.Count});
        }
        return rows;
    }
    static void ComposePeriod(StiReport rep,PeriodDef spec,string date,string marker){
        var page=rep.Pages[0];
        var period=spec.start.Replace("T"," ")+"    —    "+spec.end.Replace("T"," ");
        var label=spec.title+(spec.unit==""?"":" ("+spec.unit+")");
        var total=spec.metric switch {
            "sum"=> "Сумма    {Sum(History.Reading)}",
            "mean"=>"Среднее    {Avg(History.Reading)}",
            "counter"=>"Разность показаний    {Last(History.Reading) - First(History.Reading)}",
            _=>throw new Exception("metric")};
            rep.ReportDescription=marker;
            rep.CalculationMode=StiCalculationMode.Interpretation;
            void Add(StiBand band,string name,double height){
                band.Name=name;band.Height=height;band.Width=19;
                page.Components.Add(band);
            }
            void Cell(StiBand band,string name,string text,double x,double y,double width,int size,bool bold){
                var cell=new StiText(){Name=name,Left=x,Top=y,Width=width,Height=.9,
                    HorAlignment=StiTextHorAlignment.Center,VertAlignment=StiVertAlignment.Center,
                    Font=new Font("Arial",size,bold?FontStyle.Bold:FontStyle.Regular)};
                cell.Text.Value=text;
                if(bold)cell.Brush=new StiSolidBrush(Color.FromArgb(219,235,243));
                band.Components.Add(cell);
            }
            var header=new StiHeaderBand();
            Add(header,"Heading",2.7);
            Cell(header,"Caption",label,0,0,19,12,true);
            Cell(header,"Interval",period,0,.9,19,10,false);
            Cell(header,"TimeLabel","Время",0,1.8,9.5,10,true);
            Cell(header,"ValueLabel","Показание",9.5,1.8,9.5,10,true);
            var band=new StiDataBand(){DataSourceName="History"};
            Add(band,"Samples",.9);
            Cell(band,"TimeCell","{History."+date+"}",0,0,9.5,10,false);
            Cell(band,"NumberCell","{History.Reading}",9.5,0,9.5,10,false);
            var footer=new StiReportSummaryBand();
            Add(footer,"Summary",8);
            Cell(footer,"Total",total,0,0,19,11,true);
            var chart=new StiChart(){Name="Trend",Left=0,Top=1,Width=19,Height=6.8,DataSourceName="History"};
            chart.Series.Add(new StiLineSeries(){ValueDataColumn="History.Reading",ArgumentDataColumn="History."+date});
            footer.Components.Add(chart);
    }

    static (object,bool) ArchiveTest(ItemInstance root,PeriodDef[] forms,bool verify){
        var signal=Signal(root,new[]{"ReportBench","Reading"});
        var template=Library(root,"MainLibrary","ArchiveTemplates").Childs.First(x=>x.ItemType.TypeName=="MasterSCADA.ArchiveTemplate");
        var svc=signal.GetService<InSAT.Framework.Core.Services.Item.ScaleType.ScaleTypeService>();
        if(!verify){
            using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Test history");
            svc.ArchiveTemplateType=template;
            signal.SetProperty("MasterSCADA.Var.Historizing",true);
            tx.Commit();
        }
        SheetGuard(Convert.ToBoolean(signal.GetPropertyValue("MasterSCADA.Var.Historizing")) && svc.ArchiveTemplateType?.Id==template.Id,"archive template");
        var owner=signal.Parent;
        var result=new List<object>();
        foreach(var spec in forms){
            using var transaction=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("Test period");
            var item=verify?Find(owner.FindChildByRefNameSimple("Resources").FindChildByRefNameSimple("Reports"),spec.name,ReportType):
                owner.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(ReportType));
            if(!verify)item.DisplayName=spec.name;
            result.Add(BindHistory(item,signal,spec,!verify));
            transaction?.Commit();
        }
        return (new {created=!verify,template=template.Id,reports=result},!verify);
    }
}
