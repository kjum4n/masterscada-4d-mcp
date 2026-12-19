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

record ColumnMove(string source,string column,long current_signal,long signal);
record ReportWires(long report,ColumnMove[] moves,bool direct_provider=false);
partial class Probe {
    static object RewireReport(ItemInstance root,ReportWires spec,out bool changed){
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        bool Local(ItemInstance x){
            for(int k=0;x!=null && k<64;k++,x=x.Parent)if(x.Id==tree.Id)return true;
            return false;
        }
        ItemInstance Get(long id)=>root.ProjectInstance.ItemById(id,RequestMode.WaitRequest);
        var report=Get(spec.report);
        Guard(report!=null && report.ItemType.TypeName==ReportType &&
              report.Parent?.ItemType.TypeName=="MasterSCADA.Reports" && Local(report),"select a local object report");
        var sources=report.GetService<ReportService>().SourcesInstance;
        var commands=new List<Action>();
        var details=new List<object>();
        var ids=new HashSet<long>();
        Guard(spec.moves.Length is >=1 and <=24,"select 1..24 columns");
        foreach(var group in spec.moves.GroupBy(x=>x.source)){
            Guard(spec.direct_provider || group.Select(x=>x.current_signal).OrderBy(i=>i).SequenceEqual(group.Select(x=>x.signal).OrderBy(i=>i)),
                  "expected source permutation");
            var source=sources.Childs.Single(x=>x.DisplayName==group.Key && x.ItemType.TypeName==ReportType+".ArchiveSource");
            var columns=source.Childs.Single(x=>x.ItemType.TypeName==ReportType+".ArchiveColumnsNode");
            foreach(var move in group){
                var column=columns.Childs.Single(x=>x.DisplayName==move.column && x.ItemType.TypeName==ReportType+".ArchiveSourceColumn");
                var previous=Providers(column).Single();
                var next=Get(move.signal);
                Guard(ids.Add(column.Id) && previous.Id==move.current_signal && next!=null &&
                    previous.ItemType.TypeName==Attr && next.ItemType.TypeName==Attr &&
                    Local(previous) && Local(next),"local column mismatch");
                if(spec.direct_provider && previous.Id!=next.Id){
                    Guard(Providers(previous).SingleOrDefault()?.Id==next.Id &&
                          previous.Parent.ItemType.TypeName is Obj or InstanceType &&
                          next.Parent.ItemType.TypeName is Obj or InstanceType,"expected direct ReadValue provider");
                }
                var typ=next.GetService<ValueTypeService>()?.ValueTypeString;
                Guard(typ is "REAL" or "LREAL" or "DINT" or "INT" or "DWORD" or "LINT" &&
                    previous.GetService<ValueTypeService>()?.ValueTypeString==typ &&
                    Convert.ToBoolean(next.GetPropertyValue("MasterSCADA.Var.Historizing")) &&
                    next.GetService<InSAT.Framework.Core.Services.Item.ScaleType.ScaleTypeService>().ArchiveTemplateType!=null,
                    "expected compatible archived signals");
                details.Add(new {id=column.Id,move.source,move.column,move.signal,type=typ});
                if(previous.Id!=next.Id)commands.Add(()=>{
                    var svc=column.GetService<LinksManagementService>();
                    svc.DeleteLink(SchemeLinks.ReadValue,previous,LinkDirection.Forward);
                    svc.SetLink(SchemeLinks.ReadValue,next,LinkDirection.Forward);
                    Guard(Providers(column).Single().Id==move.signal,"wrong column provider");
                });
            }
        }
        changed=commands.Count>0;
        if(changed){
            using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Offline report column connections");
            foreach(var command in commands)command();
            tx.Commit();
        }
        return details;
    }
}
