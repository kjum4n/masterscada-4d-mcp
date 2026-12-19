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
record DesignNode(long id,string kind,Dictionary<string,JsonElement> fields);
record DesignRequest(DesignNode[] items,bool allow_library=false,bool allow_shared=false,bool allow_driver=false,bool allow_rebind=false,long trend_id=0,bool seed_pens=false,bool seed_analog=false,bool seed_alarm=false,bool seed_archive=false,bool seed_scale=false,string new_archive=null);
partial class Probe {
    const string AlarmUse="MasterSCADA.AlarmUsage", HistoryType="MasterSCADA.ArchiveTemplate",
        Channel="MasterSCADA.System.Channel",JournalUse="MasterSCADA.View.JournalUsage";
    static string Widget(ItemInstance x)=>x.FollowLink(CommonLinks.Reference,LinkDirection.Forward).FirstOrDefault()?.RefName;
    static string DesignKind(ItemInstance it){
        return it.ItemType.TypeName switch {
            PenField when IsPen(it)=>"pen",ProtocolType40=>"driver",ModuleType40=>"module",WindowType=>"screen",JournalUse=>"journal",AlarmUse=>"alarm",HistoryType=>"archive",Channel=>"channel",
            "MasterSCADA.System.Archive" or "MasterSCADA.System.EventsArchive"=>"storage",
            "MasterSCADA.Struct.Field" when it.FindPropertyValue("HiHiPriority")!=null => "limits",
            UsageType when Widget(it) is "Тренд" or "Дискретный тренд"=>"trend",
            UsageType=>"graphic",_=>null
        };
    }
    static Dictionary<string,string> KeysFor(ItemInstance it,string kind){
        var defs=new Dictionary<string,string>();
        void Add(string list){
            foreach(var entry in list.Split(' ',StringSplitOptions.RemoveEmptyEntries)){
                var pair=entry.Split('=');
                defs.Add(pair[0],pair[1]);
            }
        }
        if(kind is "screen" or "graphic" or "trend" or "journal"){
            Add("width=Designer.Layout.Width height=Designer.Layout.Height fill=Designer.Element.Fill");
            if(kind!="screen")Add("x=Designer.Layout.X y=Designer.Layout.Y border=Designer.Element.Stroke border_width=Designer.Element.BorderThickness");
        }
        switch(kind){
            case "graphic":
                if(Widget(it) is "Текст" or "Кнопка" or "Кнопка с фиксацией")
                    Add("text=Designer.Font.Text font_size=Designer.Font.Size font_color=Designer.Font.Stroke bold=Designer.Font.Bold italic=Designer.Font.Italic");
                break;
            case "journal":Add("show_filter=FilterVisibility show_legend=ShowLegend show_toolbar=ToolbarVisibility show_status=ShowStatusBar autoscroll=Autoscroll show_list=GridVisibility show_scrollbar=ShowVerticalScrollBar show_selection=IsChecked");
                defs.Add("show_tree","Дерево выбора объектов");break;
            case "trend":Add("ticks=TickCountX tick_height=TickHeightX axis_width=AxisThicknessX resample=ResampleInterval bad_color=ColorUnreliableLine scrollbar=ShowVerticalScrollbar");break;
            case "pen":
                Add("source_id=~source color=@Designer.Element.Stroke visible=@Designer.Layer.IsVisible constant=@DrawConstant");
                if(Widget(it.Parent.Parent.Parent)=="Тренд"){
                    Add("min_y=@MinY max_y=@MaxY label=@YAxisLabel unit=@Unit format=@YFormat ticks_y=@TickCountY thickness=@Thickness autoscale=@Autoscale point_size=@PointSize");
                    defs.Add("show_axis","@Отображать ось значений");
                    defs.Add("group","@Название группы");
                }
                break;
            case "module":if(Driver40(it)=="snmp")Add("ip=$Ip timeout_ms=$Timeout retries=$Retries request_size=$CountInRequest");break;
            case "driver":
                if(Driver40(it)=="opcua")Add("endpoint=$URI keepalive_ms=$KeepAlivePeriod read_ms=$ReadPeriod resubscribe_ms=$ResubscriptionPeriod read_limit=$MaxValuesInReadRequest publish_limit=$MaxNotificationPerPublish nodes_per_query=$SubscribeNodesPerQuery");
                if(Driver40(it)=="snmp")Add("parallel=$ParallelPoll");
                break;
            case "channel":
                if(Driver40(it)=="opcua")Add("node_id=$NodeId");
                if(Driver40(it)=="snmp")Add("oid=$oid");
                Add("raw_min=MasterSCADA.Channel.SourceMin raw_max=MasterSCADA.Channel.SourceMax scaled_min=MasterSCADA.Channel.TargetMin scaled_max=MasterSCADA.Channel.TargetMax scaling=MasterSCADA.Channel.UseScaling");break;
            case "storage":Add("autosave=MasterSCADA.Archive.AutoSave autosave_ms=MasterSCADA.Archive.AutoSaveInterval");break;
            case "limits":Add("high_high_text=HiHiText high_text=HiText low_text=LoText low_low_text=LoLoText high_priority=HiPriority high_high_priority=HiHiPriority low_priority=LoPriority low_low_priority=LoLoPriority");break;
            case "alarm":Add("message=@Message severity=@Severity");break;
            case "archive":Add("deadband=@Deadband percent=@DeadbandPercent min_ms=@MinWritePeriod max_ms=@MaxWritePeriod on_change=@WriteByChange on_shutdown=@WriteOnShutdown all_samples=@WriteAll");break;
        }
        return defs;
    }
    static ItemInstance DesignChild(ItemInstance it,string prop)=>it.Childs.FirstOrDefault(x=>x.RefName==prop.Substring(1) &&
        x.ItemType.TypeName is "MasterSCADA.Alarm.Var" or "MasterSCADA.Scale.Var" or "MasterSCADA.Struct.Field");
    static long Millis(string s){
        if(s.Contains(':') && TimeSpan.TryParse(s,CultureInfo.InvariantCulture,out var span))return checked((long)span.TotalMilliseconds);
        s=s.Trim().ToLowerInvariant().Replace("t#","").Replace(" ","");
        var spans=Regex.Matches(s,@"([0-9]+)(ms|d|h|m|s)");
        Guard(spans.Count>0 && string.Concat(spans.Select(z=>z.Value))==s,"unsupported TIME");
        return spans.Sum(m=>long.Parse(m.Groups[1].Value,CultureInfo.InvariantCulture)*(m.Groups[2].Value switch {
            "d"=>86400000,"h"=>3600000,"m"=>60000,"s"=>1000,_=>1}));
    }
    static object ReadDesignValue(ItemInstance it,string k){
        if(k=="~source")return PenSource(PenInput(RefField(it)))?.Id;
        if(k.StartsWith("$"))return SettingValue40(it,k);
        if(k.StartsWith("@")){
            var child=DesignChild(it,k);
            if(child==null)return null;
            var v=child.GetService<ValueTypeService>();
            string raw=v.ValueString;
            return v.ValueTypeString switch{
                "DINT" or "INT"=>int.Parse(raw,CultureInfo.InvariantCulture),
                "TIME"=>Millis(raw),"BOOL"=>bool.Parse(raw),
                "LREAL" or "REAL"=>double.Parse(raw.Replace(',','.'),CultureInfo.InvariantCulture),
                "STRING" or "HMI.SolidColorType"=>raw,_=>null};
        }
        object val=it.FindPropertyValue(k)??it.GetPropertyValue(k);
        return val is TimeSpan span?(object)(long)span.TotalMilliseconds:val;
    }
    static bool DynamicField(ItemInstance it,string k){
        if(k.StartsWith("$")){
            var field=Settings40(it).Single(x=>x.RefName==k.Substring(1));
            return Providers(field).Any() || PenInput(field)!=null;
        }
        if(k.StartsWith("@")){
            var c=DesignChild(it,k);
            return c==null || PenInput(c)!=null || Providers(c).Any() || c.FollowLink(SchemeLinks.InLink,LinkDirection.Forward).Any();
        }
        if(!it.ItemType.TypeName.StartsWith("MasterSCADA.View."))return false;
        var pin=it.FindChildByRefNameSimple("Parameters")?.Childs.FirstOrDefault(c=>c.RefName==k);
        return pin!=null && (Providers(pin).Any() || pin.FollowLink(SchemeLinks.InLink,LinkDirection.Forward).Any()
            || pin.FollowLink(SchemeLinks.InLink,LinkDirection.Backward).Any() || pin.FollowLink(SchemeLinks.OutLink,LinkDirection.Forward).Any());
    }
    static void SetDesign(ItemInstance it,string key,JsonElement input){
        if(key=="~source"){Rebind40(it,input.GetInt64());return;}
        if(key.StartsWith("@") || key.StartsWith("$")){
            var child=key.StartsWith("$")?Settings40(it).Single(x=>x.RefName==key.Substring(1)):DesignChild(it,key);
            var v=child.GetService<ValueTypeService>();
            v.ValueString=input.ValueKind switch{
                JsonValueKind.String=>input.GetString(),JsonValueKind.True=>"True",JsonValueKind.False=>"False",
                _ when v.ValueTypeString=="TIME"=>input.GetInt64().ToString(CultureInfo.InvariantCulture)+"ms",
                _=>input.GetRawText()};
            return;
        }
        var old=it.FindPropertyValue(key)??it.GetPropertyValue(key);
        object next=input.ValueKind switch{
            JsonValueKind.True=>true,JsonValueKind.False=>false,JsonValueKind.String=>input.GetString(),
            _ when old is TimeSpan=>TimeSpan.FromMilliseconds(input.GetInt64()),
            _ when old is short=>input.GetInt16(),
            _ when old is int=>input.GetInt32(),
            _ when old is byte=>input.GetByte(),
            _ when old is long=>input.GetInt64(),
            _ when old is float=>input.GetSingle(),
            _=>input.GetDouble()};
        it.SetProperty(key,next);
    }
    static object DesignStep(ItemInstance root,DesignRequest req,out bool changed){
        if(req.new_archive!=null){
            var name=req.new_archive;
            Guard(req.items.Length==1 && req.items[0].kind=="archive" && req.items[0].id==0 &&
                Regex.IsMatch(name,@"\A[\p{L}_][\p{L}\p{Nd}_ -]{0,47}\z") && name==name.Trim(),"local archive template name");
            var lib=Library(root,"ProjectLibrary");
            var box=lib.FindChildByRefNameSimple("ArchiveTemplates");
            Guard(box!=null,"local archive folder not found");
            var archive=box.Childs.SingleOrDefault(x=>string.Equals(x.DisplayName,name,StringComparison.OrdinalIgnoreCase));
            var created=archive==null;
            if(created){
                using var insert=root.ProjectInstance.ActionManager.CreateTransaction("Create local archive template");
                archive=lib.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(HistoryType));
                Guard(archive!=null && archive.Parent.Id==box.Id,"unexpected archive template parent");
                archive.DisplayName=name;
                insert.Commit();
            }
            Guard(archive.ItemType.TypeName==HistoryType && archive.DisplayName==name,"local template name conflict");
            var record=new DesignNode(archive.Id,"archive",created?req.items[0].fields:null);
            var rows=DesignStep(root,new DesignRequest(new[]{record},allow_library:true),out var edited);
            Guard(created || !edited,"existing template changed");
            changed=created;
            return new{created,rows};
        }
        if(req.trend_id!=0){
            Guard(req.items.Length==0,"read pens only");
            var trend=root.ProjectInstance.ItemById(req.trend_id,RequestMode.WaitRequest);
            Guard(trend!=null && DesignKind(trend)=="trend","expected trend");
            var data=trend.Childs.Single(c=>c.ItemType.TypeName=="MasterSCADA.View.ViewUsageParameters").Childs.Single(c=>c.RefName=="PensData");
            req=req with{items=data.Childs.Where(IsPen).OrderBy(c=>c.SiblingIndex).Select(c=>new DesignNode(c.Id,"pen",null)).ToArray()};
            if(req.items.Length==0){changed=false;return Array.Empty<object>();}
        }
        Guard(req.items.Length is >=1 and <=48 && req.items.Select(i=>i.id).Distinct().Count()==req.items.Length,"design selection");
        var local=root.FindChildByRefNameSimple("LibraryRoot")?.FindChildByRefNameSimple("ProjectLibrary");
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        var system=root.FindChildByRefNameSimple("SystemRoot");
        ValidateSwitch40(root,req);
        var list=new List<object>();changed=false;
        using var tx=req.items.Any(x=>x.fields?.Count>0)?root.ProjectInstance.ActionManager.CreateTransaction("Offline design batch"):null;
        foreach(var row in req.items){
            var it=root.ProjectInstance.ItemById(row.id,RequestMode.WaitRequest);
            Guard(it!=null,"design item missing");
            string kind=DesignKind(it);
            Guard(kind!=null && (row.kind==null || row.kind==kind),"design type mismatch");
            string scope=null;
            var path=new List<long>();
            for(var a=it;a!=null && path.Count<60;a=a.Parent){
                path.Add(a.Id);
                if(a.Id==local?.Id)scope="library";
                else if(a.Id==tree?.Id)scope="project";
                else if(a.Id==system?.Id)scope="system";
            }
            Guard(scope!=null,"external libraries are read-only");
            var defs=KeysFor(it,kind);
            var locked=new List<string>();
            Dictionary<string,object> Values(){
                var data=new Dictionary<string,object>();
                foreach(var kv in defs){
                    try{
                        var v=ReadDesignValue(it,kv.Value);
                        if(v!=null && (v is string || v.GetType().IsPrimitive || v is decimal))data[kv.Key]=v;
                        else if(!locked.Contains(kv.Key))locked.Add(kv.Key);
                    }catch{if(!locked.Contains(kv.Key))locked.Add(kv.Key);}
                }
                if(kind=="journal"){
                    // Diagnostic fields are deliberately absent from KeysFor and cannot be written.
                    void ReadFlag(string name,string key){
                        try{
                            if(!DynamicField(it,key) && ReadDesignValue(it,key) is bool value)data[name]=value;
                        }catch{ /* A missing property is not evidence of a disabled flag. */ }
                    }
                    ReadFlag("global_scope","IsGlobal");
                    ReadFlag("use_archive","UseArchive");
                    ReadFlag("time_filter","UseTimeFilter");
                    try{
                        if(!DynamicField(it,"ObjectUID"))data["object_override_present"]=ReadDesignValue(it,"ObjectUID")!=null;
                    }catch{ /* Unresolved object. */ }
                }
                return data;
            }
            var before=Values();
            foreach(var kv in defs)if(!locked.Contains(kv.Key) && DynamicField(it,kv.Value))locked.Add(kv.Key);
            if(kind=="channel" && (Convert.ToBoolean(it.GetPropertyValue("MasterSCADA.Channel.InheritFromScale")) ||
                new[]{"raw_min","raw_max","scaled_min","scaled_max"}.Any(k=>!before.ContainsKey(k))))
                locked.AddRange(defs.Where(p=>!p.Value.StartsWith("$")).Select(p=>p.Key));
            var archiveLink=TypesManager.Instance.LinkTypes.First(t=>t.TypeName=="MasterSCADA.HasArchiveTemplate");
            var consumers=kind=="archive"?it.FollowLink(archiveLink,LinkDirection.Backward).Select(a=>a.Id).OrderBy(a=>a).ToArray():Array.Empty<long>();
            var touched=it.Childs.Where(x=>x.ItemType.TypeName is "MasterSCADA.Alarm.Var" or "MasterSCADA.Scale.Var" or "MasterSCADA.Attribute" or "MasterSCADA.Struct.Field")
                .Concat(kind is "driver" or "module" or "channel"?Settings40(it):Enumerable.Empty<ItemInstance>())
                .Concat(it.FindChildByRefNameSimple("Parameters")?.Childs??Enumerable.Empty<ItemInstance>()).Prepend(it).ToArray();
            var links=new SortedSet<string>();
            foreach(var node in touched)foreach(var link in new[]{CommonLinks.Reference,SchemeLinks.ReadValue,SchemeLinks.InLink,SchemeLinks.OutLink})
                foreach(var dir in new[]{LinkDirection.Forward,LinkDirection.Backward})
                    foreach(var dest in node.FollowLink(link,dir))links.Add($"{node.Id}/{link.TypeName}/{dir}/{dest.Id}");
            Guard(links.Count<8192,"too many links");
            if(row.fields?.Count>0){
                Guard(!row.fields.Keys.Any(k=>defs.GetValueOrDefault(k)?.StartsWith("$")==true) || req.allow_driver,"confirm offline driver edit");
                Guard(kind!="limits","structured limits are read-only");
                Guard(scope!="library" || req.allow_library,"confirm local library changes");
                Guard(consumers.Length==0 || req.allow_shared,"confirm shared archive changes");
                foreach(var pair in row.fields){
                    Guard(defs.ContainsKey(pair.Key) && !locked.Contains(pair.Key),"property not editable: "+pair.Key);
                    var value=pair.Value;
                    if(value.ValueKind==JsonValueKind.Number && Convert.ToDouble(before[pair.Key],CultureInfo.InvariantCulture)==value.GetDouble())continue;
                    if(JsonSerializer.Serialize(before[pair.Key])==JsonSerializer.Serialize(value))continue;
                    SetDesign(it,defs[pair.Key],value);
                    changed=true;
                }
            }
            if(row.fields?.ContainsKey("source_id")==true){
                var pin=RefField(it);
                var prefix=$"{pin.Id}/{SchemeLinks.OutLink.TypeName}/{LinkDirection.Backward}/";
                Guard(links.RemoveWhere(s=>s.StartsWith(prefix,StringComparison.Ordinal))==1,"original pen edge");
                links.Add(prefix+PenInput(pin).Id);
            }
            var after=Values();
            list.Add(new {id=row.id,kind,scope,path,name=it.DisplayName,template=kind=="pen"?Widget(it.Parent.Parent.Parent):Widget(it),driver=kind is "driver" or "module" or "channel"?Driver40(it):null,before,after,
                 locked=locked.Distinct().OrderBy(x=>x).ToArray(),links=links.ToArray(),consumers});
        }
        if(changed)tx.Commit();
        return list;
    }
}
