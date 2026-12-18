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
record SourceChange(string source,string start,string end,int? interval,bool reset);
record BandChange(string band,FilterClause[] filters);
record ChangeSet(Dictionary<string,string> captions,SourceChange[] archives,BandChange[] bands,Dictionary<string,double> parameters);
record ExistingRequest(long report,ChangeSet changes);
partial class Probe {
    static bool EditableCell(StiText c)=>c.GetType()==typeof(StiText) && !c.AllowHtmlTags &&
        !(c.Text.Value??"").Any(x=>x=='{'||x=='}');
    static Type Primitive(StiDataColumn col)=>Nullable.GetUnderlyingType(col.Type)??col.Type;
    static bool NumberColumn(StiDataColumn c)=>c is MsArchiveBindedColumn && Primitive(c).Name is
        "Byte" or "SByte" or "Int16" or "UInt16" or "Int32" or "UInt32" or "Int64" or "UInt64" or "Single" or "Double" or "Decimal";
    static bool NumberVariable(StiVariable v)=>v.Type==typeof(double) && v.InitBy.ToString()=="Value" &&
        !v.ReadOnly && !v.Inherited && !v.IsCategory && !v.AllowUseAsSqlParameter;
    static object Snapshot(ItemInstance item,StiReport rep){
        var parts=rep.GetComponents().Cast<StiComponent>().ToArray();
        SheetGuard(parts.Length<=2000 && rep.Dictionary.DataSources.Count<=64,"report too large");
        var vars=rep.Dictionary.Variables.Cast<StiVariable>().Select(v=>new{
            name=v.Name,type=v.Type?.Name,prompt=v.RequestFromUser,editable=NumberVariable(v),
            value=NumberVariable(v)?v.Value:null,init=v.InitBy.ToString()}).ToArray();
        var sources=rep.Dictionary.DataSources.Cast<StiDataSource>().Select(ds=>new{
            name=ds.Name,kind=ds.GetType().Name,
            columns=ds.Columns.Cast<StiDataColumn>().Select(c=>new{
                name=c.Name,type=Primitive(c).Name,kind=c.GetType().Name,numeric=NumberColumn(c),
                link=c is MsArchiveBindedColumn a?ReportHlp.GetLinkedItem(a)?.Id:
                    c is MsVariableColumn v?ReportHlp.GetLinkedItem(v)?.Id:null}).ToArray(),
            parameters=ds.Parameters.OfType<MsParameterBase>().Select(p=>new{
                name=p.Name,key=p.NameInternal,expression=p.Expression??""}).ToArray()
        }).ToArray();
        var components=parts.Select(c=>new{
            name=c.Name,parent=c.Parent?.Name,kind=c.GetType().Name,
            box=new[]{c.Left,c.Top,c.Width,c.Height}.Select(x=>Math.Round(x,4)).ToArray(),
            text=(c as StiText)?.Text.Value,editable=c is StiText t && EditableCell(t)
        }).ToArray();
        var bands=parts.OfType<StiDataBand>().Select(b=>new{
            name=b.Name,source=b.DataSourceName,enabled=b.FilterOn,mode=b.FilterMode.ToString(),
            filters=b.Filters.Cast<StiFilter>().Select(f=>new{
                item=f.Item.ToString(),column=f.Column,op=f.Condition.ToString(),type=f.DataType.ToString(),
                value=f.Value1,upper=f.Value2,expression=f.Expression?.Value}).ToArray()
        }).ToArray();
        var result=new{report=item.Id,name=item.DisplayName,pages=rep.Pages.Count,description=rep.ReportDescription,
            calculation=rep.CalculationMode.ToString(),sources,components,bands,variables=vars};
        SheetGuard(JsonSerializer.Serialize(result).Length<1500000,"report too large");
        return result;
    }
    static (object,bool) ExistingReport(ItemInstance root,ExistingRequest req){
        var item=root.ProjectInstance.ItemById(req.report,RequestMode.WaitRequest);
        SheetGuard(item?.ItemType.TypeName==ReportType,"expected a report ID");
        var rep=ReportHlp.LoadAndInit(item);
        var before=Snapshot(item,rep);
        if(req.changes==null)return (before,false);
        var edit=req.changes;
        using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Report template changes");
        var parts=rep.GetComponents().Cast<StiComponent>().ToArray();
        foreach(var pair in edit.captions){
            var c=parts.OfType<StiText>().SingleOrDefault(x=>x.Name==pair.Key);
            SheetGuard(c!=null && EditableCell(c),"select a plain text component");
            SheetGuard(!pair.Value.Any(x=>x=='{'||x=='}'||char.IsControl(x)),"literal text required");
            if(c.Text.Value==pair.Value)continue;
            if(!c.WordWrap)Fits(c,pair.Value);
            c.Text.Value=pair.Value;
        }
        foreach(var setting in edit.archives){
            var ds=rep.Dictionary.DataSources.Cast<StiDataSource>().Single(d=>d.Name==setting.source);
            SheetGuard(ds is MsArchiveSource,"select an archive");
            void Set(string key,string text){
                var p=ds.Parameters.OfType<MsParameterBase>().Single(x=>x.NameInternal==key);
                p.Expression=text;
            }
            if(setting.reset || setting.start!=null){
                Set("startTime",setting.reset?"":TimeExpression(setting.start));
                Set("endTime",setting.reset?"":TimeExpression(setting.end));
            }
            if(setting.reset || setting.interval!=null)
                Set("resampleInterval",setting.reset?"":setting.interval.Value.ToString(CultureInfo.InvariantCulture));
        }
        foreach(var pair in edit.parameters){
            var v=rep.Dictionary.Variables.Cast<StiVariable>().SingleOrDefault(x=>x.Name==pair.Key);
            SheetGuard(v!=null && NumberVariable(v),"editable numeric parameter required");
            v.Value=pair.Value.ToString("R",CultureInfo.InvariantCulture);
        }
        foreach(var setting in edit.bands){
            var band=parts.OfType<StiDataBand>().Single(x=>x.Name==setting.band);
            var ds=rep.Dictionary.DataSources.Cast<StiDataSource>().Single(x=>x.Name==band.DataSourceName);
            SheetGuard(ds is MsArchiveSource && band.Filters.Cast<StiFilter>().All(f=>
                f.Item==StiFilterItem.Expression || f.Item==StiFilterItem.Value && (f.DataType==StiFilterDataType.Numeric ||
                f.DataType==StiFilterDataType.Expression && f.Value1.StartsWith("Mcp",StringComparison.Ordinal)
                && rep.Dictionary.Variables.Cast<StiVariable>().Any(v=>v.Name==f.Value1 && NumberVariable(v)))),
                "custom filters are protected");
            foreach(var f in setting.filters){
                SheetGuard(ds.Columns.Cast<StiDataColumn>().Any(c=>c.Name==f.column && NumberColumn(c)),"numeric archive column required");
                if(f.parameter!=null){
                    var v=rep.Dictionary.Variables.Cast<StiVariable>().SingleOrDefault(x=>string.Equals(x.Name,f.parameter,StringComparison.OrdinalIgnoreCase));
                    SheetGuard(v==null || (v.Name==f.parameter && NumberVariable(v) && v.RequestFromUser),"parameter conflict");
                }
            }
            WriteFilters(rep,band,setting.filters);
        }
        var after=Snapshot(item,rep);
        var changed=JsonSerializer.Serialize(before)!=JsonSerializer.Serialize(after);
        if(changed){ReportHlp.Save(rep,item);tx.Commit();}
        return (new{before,after,changed},changed);
    }
}
