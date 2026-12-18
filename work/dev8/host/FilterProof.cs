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
using MasterSCADA.Report.Common.StimulsoftTypes.Parameters;
using MasterSCADA.Report.Common.StimulsoftTypes.Columns;
using MasterSCADA.Report.Common.StimulsoftTypes.Sources;
record FilterClause(string column,string op,double value,string parameter=null);
record ProofFilters(FilterClause[] filters,double[] samples);
partial class Probe{
    // One conjunction is interpreted consistently even with multiple comparisons on one field.
    static string Predicate(string source,FilterClause[] conditions){
        bool Identifier(string s)=>System.Text.RegularExpressions.Regex.IsMatch(s,@"\A[\p{L}_][\p{L}\p{Nd}_]*\z");
        SheetGuard(Identifier(source),"invalid report source name");
        return string.Join(" && ",conditions.Select(f=>{
            SheetGuard(Identifier(f.column) && (f.parameter==null || Identifier(f.parameter) &&
                f.parameter.StartsWith("Mcp",StringComparison.Ordinal)) && double.IsFinite(f.value),"invalid filter operand");
            var op=f.op switch{
                "GreaterThan"=>">","GreaterThanOrEqualTo"=>">=","LessThan"=>"<","LessThanOrEqualTo"=>"<=",
                "EqualTo"=>"==","NotEqualTo"=>"!=",_=>throw new Exception("unsupported comparison")};
            var literal=f.parameter??f.value.ToString("R",CultureInfo.InvariantCulture);
            return "("+source+"."+f.column+" "+op+" "+literal+")";
        }));
    }
    static void WriteFilters(StiReport rep,StiDataBand band,FilterClause[] filters){
        band.Filters.Clear();
        band.FilterOn=filters.Length!=0;
        band.FilterMode=StiFilterMode.And;
        foreach(var f in filters){
            string val=f.value.ToString("R",CultureInfo.InvariantCulture);
            if(f.parameter!=null){
                var v=rep.Dictionary.Variables[f.parameter];
                if(v==null){
                    v=new StiVariable(f.parameter,typeof(double)){RequestFromUser=true};
                    rep.Dictionary.Variables.Add(v);
                }
                v.Value=val;
            }
        }
        if(filters.Length>0)band.Filters.Add(new StiFilter(Predicate(band.DataSourceName,filters)));
    }
    static (object,bool) FilterBench(ItemInstance root,string name,FilterClause[] clauses,bool verify){
        var owner=Signal(root,new[]{"ReportBench","Reading"}).Parent;
        var item=Find(owner.FindChildByRefNameSimple("Resources").FindChildByRefNameSimple("Reports"),name,ReportType);
        var rep=ReportHlp.LoadAndInit(item);
        var band=(StiDataBand)rep.Pages[0].Components["Samples"];
        if(!verify){
            using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Synthetic report filters");
            WriteFilters(rep,band,clauses);
            ReportHlp.Save(rep,item);
            tx.Commit();
        }
        SheetGuard(band.FilterOn && band.FilterMode==StiFilterMode.And && band.Filters.Count==1 &&
            band.Filters[0].Expression.Value==Predicate("History",clauses),"filter readback");
        foreach(var x in clauses){
            var literal=x.value.ToString("R",CultureInfo.InvariantCulture);
            if(x.parameter!=null){
                var v=rep.Dictionary.Variables[x.parameter];
                SheetGuard(NumberVariable(v) && v.RequestFromUser && v.Value==literal,"parameter mismatch");
            }
        }
        return (new {report=item.Id,filters=clauses,predicate=Predicate("History",clauses)},!verify);
    }
    static object CheckFilters(ProofFilters req){
        using var rep=new StiReport();
        var t=new System.Data.DataTable("History");
        t.Columns.Add("Time",typeof(DateTime));
        t.Columns.Add("Reading",typeof(double));
        for(int j=0;j<req.samples.Length;j++)t.Rows.Add(new DateTime(2024,1,1).AddSeconds(j),req.samples[j]);
        rep.RegData(t);rep.Dictionary.Synchronize();
        var spec=new PeriodDef("Proof","Контроль","ед.","day","2024-01-01T00:00:00","2024-01-02T00:00:00","sum");
        ComposePeriod(rep,spec,"Time","proof");
        var band=(StiDataBand)rep.Pages[0].Components["Samples"];
        WriteFilters(rep,band,req.filters);
        rep.Render(false);
        var texts=rep.RenderedPages.Cast<StiPage>().SelectMany(p=>p.Components.OfType<StiText>()).ToArray();
        double ReadNumber(string value)=>double.Parse(value.Replace(',','.'),CultureInfo.InvariantCulture);
        var values=texts.Where(x=>x.Name=="NumberCell").Select(x=>ReadNumber(x.Text.Value)).ToArray();
        var line=texts.FirstOrDefault(x=>x.Name=="Total")?.Text.Value;
        return new {values,total=values.Length>0?ReadNumber(line.Split(' ',StringSplitOptions.RemoveEmptyEntries).Last()):0};
    }
}
