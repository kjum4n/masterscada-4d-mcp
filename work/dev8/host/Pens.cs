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

using MasterSCADA.Scheme.Services;
using MasterSCADA.Scheme.Types;

using System.Text.RegularExpressions;
partial class Probe {
    const string PenField="MasterSCADA.Var.ArrayField", ProtocolType40="MasterSCADA.System.Protocol", ModuleType40="MasterSCADA.System.IOModule", Setting40="MasterSCADA.System.Setting";
    static bool IsPen(ItemInstance it)=>it.ItemType.TypeName==PenField && it.Parent?.RefName=="PensData" &&
        it.Parent.Parent?.Parent?.ItemType.TypeName==UsageType && DesignKind(it.Parent.Parent.Parent)=="trend";
    static IEnumerable<ItemInstance> Settings40(ItemInstance it)=>it.Childs.Where(x=>x.ItemType.TypeName==
        (it.ItemType.TypeName==Channel?"MasterSCADA.System.ChannelSettings":"Item")).SelectMany(x=>x.Childs)
        .Where(x=>x.ItemType.TypeName==Setting40);
    static string Driver40(ItemInstance it){
        var keys=Settings40(it).Select(x=>x.RefName).ToHashSet();
        return it.ItemType.TypeName switch{
            Channel when keys.Contains("NodeId")=>"opcua",
            Channel when keys.Contains("oid")=>"snmp",
            ProtocolType40 when keys.IsSupersetOf(new[]{"URI","KeepAlivePeriod","ReadPeriod","ResubscriptionPeriod"})=>"opcua",
            ProtocolType40 when keys.Contains("ParallelPoll") && it.Childs.Any(x=>x.ItemType.TypeName==ModuleType40 && Driver40(x)=="snmp")=>"snmp",
            ModuleType40 when keys.IsSupersetOf(new[]{"Ip","Retries","Timeout","CountInRequest","Community"})=>"snmp",
            _=>null};
    }
    static ItemInstance PenInput(ItemInstance field)=>field.FollowLink(SchemeLinks.OutLink,LinkDirection.Backward).SingleOrDefault();
    static ItemInstance PenSource(ItemInstance conn)=>conn?.FollowLink(SchemeLinks.InLink,LinkDirection.Backward).SingleOrDefault();
    static ItemInstance RefField(ItemInstance pen)=>pen.Childs.Single(x=>x.RefName=="ReferenceParameter");
    static object SettingValue40(ItemInstance it,string k){
        var field=Settings40(it).Single(x=>x.RefName==k.Substring(1));
        var svc=field.GetService<ValueTypeService>();
        var raw=svc.ValueString;
        if(k=="$URI" && !Regex.IsMatch(raw,@"^opc\.tcp://[A-Za-z0-9.\-]+(:[0-9]{1,5})?(/[A-Za-z0-9_.\-]*)*\z",RegexOptions.IgnoreCase))return null;
        if(k=="$Ip" && !Regex.IsMatch(raw,@"^[0-9.]{7,15}\z"))return null;
        return svc.ValueTypeString switch{
            "DINT" or "INT" or "UINT" or "UDINT"=>long.Parse(raw,CultureInfo.InvariantCulture),
            "TIME"=>Millis(raw),"BOOL"=>bool.Parse(raw),"STRING"=>raw,_=>null};
    }

    static void ValidateSwitch40(ItemInstance root,DesignRequest req){
        var edits=req.items.Where(r=>r.fields?.ContainsKey("source_id")==true).ToArray();
        if(edits.Length==0)return;
        Guard(req.allow_rebind,"confirm pen signal swap");
        var old=new List<long>();var next=new List<long>();long? owner=null;
        foreach(var e in edits){
            var p=root.ProjectInstance.ItemById(e.id,RequestMode.WaitRequest);
            Guard(p!=null && IsPen(p) && (owner==null || owner==p.Parent.Id),"select pens in one trend");
            owner=p.Parent.Id;
            var edge=PenInput(RefField(p));
            var src=PenSource(edge);
            Guard(src!=null && edge.ItemType.TypeName=="MasterSCADA.View.Connection" &&
                edge.FollowLink(SchemeLinks.OutLink,LinkDirection.Forward).Single().Id==RefField(p).Id,"simple pen input required");
            old.Add(src.Id);next.Add(e.fields["source_id"].GetInt64());
        }
        Guard(old.OrderBy(x=>x).SequenceEqual(next.OrderBy(x=>x)),"only permutations of selected signals are allowed");
    }
    static void Rebind40(ItemInstance it,long desired){
        var edge=PenInput(RefField(it));
        var prev=PenSource(edge);
        var src=it.ProjectInstance.ItemById(desired,RequestMode.WaitRequest);
        Guard(src.ItemType.TypeName==prev.ItemType.TypeName,"incompatible pen source types");
        var field=RefField(it);
        Guard(!edge.Childs.Any(),"complex pen connection");
        edge.GetService<LinksManagementService>().DeleteLink(SchemeLinks.InLink,prev,LinkDirection.Backward);
        Guard(PenInput(field)==null,"detach pen input failed");
        Guard(CreateViewLinkService.Connect(field,src,true,null,true,false),"editor refused pen input");
        Guard(PenSource(PenInput(RefField(it)))?.Id==desired,"signal rebind failed");
    }
}
