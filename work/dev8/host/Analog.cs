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

using MasterSCADA.Scheme.Services;
using MasterSCADA.Scheme.Types;

using MasterSCADA.Scheme.Services.ValueType;
using InSAT.Framework.Core.Services.Item.ScaleType;
record AnalogChoice(long id,Dictionary<string,double> values=null,
                    Dictionary<string,string> messages=null,Dictionary<string,int> priorities=null);
partial class Probe {
    static object AnalogSettings(ItemInstance root,AnalogChoice[] requests,out bool changed){
        Guard(requests.Length is >=1 and <=32 && requests.Select(x=>x.id).Distinct().Count()==requests.Length,"analog selection");
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        var convert=typeof(MasterSCADA.Scripts.Model.ObjectItem).Assembly.GetType("MasterSCADA.Scripts.Model.ItemConverter",true)
            .GetMethod("GetItem",BindingFlags.Static|BindingFlags.Public);
        bool Local(ItemInstance x){
            for(int k=0;x!=null && k<64;k++,x=x.Parent)if(x.Id==tree.Id)return true;
            return false;
        }
        var results=new List<object>();
        changed=false;
        bool Writes(AnalogChoice x)=>x.values!=null || x.messages!=null || x.priorities!=null;
        var editing=requests.Any(Writes);
        using var tx=editing?root.ProjectInstance.ActionManager.CreateTransaction("Offline analog thresholds"):null;
        foreach(var req in requests){
            var it=root.ProjectInstance.ItemById(req.id,RequestMode.WaitRequest);
            Guard(it!=null && it.ItemType.TypeName==Attr && it.Parent?.ItemType.TypeName==Obj && Local(it),"local attribute required");
            var typ=it.GetService<ValueTypeService>().ValueTypeString;
            var svc=it.GetService<ScaleTypeService>();
            var kind=svc.ScaleType?.ItemType.TypeName;
            if(kind!="MasterSCADA.Scale.AI"){
                Guard(!Writes(req),"analog scale required");
                results.Add(new {id=it.Id,name=it.DisplayName,type=typ,kind,editable=false});
                continue;
            }
            var signal=(MasterSCADA.Scripts.Model.AttributeItem)convert.Invoke(null,new object[]{it});
            var ai=(MasterSCADA.Scripts.Model.ScaleAIItem)signal.Scale;
            var settings=svc.GetSettingsItem();
            bool own=settings!=null && settings.Parent?.Id==it.Id && settings.ItemType.TypeName=="MasterSCADA.System.ScaleSettings";
            var links=new SortedSet<string>();
            bool dynamic=false;
            foreach(var node in new[]{it}.Concat(own?settings.Childs.Append(settings):Array.Empty<ItemInstance>())){
                foreach(var link in new[]{CommonLinks.Reference,SchemeLinks.ReadValue,SchemeLinks.InLink,SchemeLinks.OutLink})
                    foreach(var dir in new[]{LinkDirection.Forward,LinkDirection.Backward})
                        foreach(var dest in node.FollowLink(link,dir)){
                            links.Add($"{node.Id}/{link.TypeName}/{dir}/{dest.Id}");
                            if(node.Id!=it.Id && link!=CommonLinks.Reference)dynamic=true;
                        }
            }
            Guard(links.Count<=2048,"too many links");
            var editable=own && !dynamic && (typ=="REAL" || typ=="LREAL");
            void CheckSetting(string name){
                Guard(editable,"fixed local scale required");
                var found=settings.Childs.Where(x=>x.RefName==name).ToArray();
                Guard(found.Length==0 || (found.Length==1 && found[0].ItemType.TypeName=="MasterSCADA.Scale.Var"),
                      "invalid local scale setting");
            }
            if(req.messages!=null){
                Guard(req.messages.Count is >=1 and <=4,"message count");
                foreach(var (key,v) in req.messages){
                    CheckSetting(key+"Text");
                    Guard(!string.IsNullOrWhiteSpace(v) && v.Length<=180 && v==v.Trim() && !"=+-@".Contains(v[0])
                          && !v.Any(c=>char.IsControl(c) || "{}<>\\".Contains(c)),"plain alarm message");
                    switch(key){
                        case "LoLo" when ai.UseLoLo:ai.LoLoText=v;break;
                        case "Lo" when ai.UseLo:ai.LoText=v;break;
                        case "Hi" when ai.UseHi:ai.HiText=v;break;
                        case "HiHi" when ai.UseHiHi:ai.HiHiText=v;break;
                        default:throw new Exception("Disabled or unsupported threshold");
                    }
                    changed=true;
                }
            }
            if(req.priorities!=null){
                Guard(req.priorities.Count is >=1 and <=4,"priority count");
                foreach(var (key,v) in req.priorities){
                    CheckSetting(key+"Priority");
                    Guard(v is >=1 and <=1000,"priority range");
                    switch(key){
                        case "LoLo" when ai.UseLoLo:ai.LoLoPriority=v;break;
                        case "Lo" when ai.UseLo:ai.LoPriority=v;break;
                        case "Hi" when ai.UseHi:ai.HiPriority=v;break;
                        case "HiHi" when ai.UseHiHi:ai.HiHiPriority=v;break;
                        default:throw new Exception("Disabled or unsupported threshold");
                    }
                    changed=true;
                }
            }
            if(req.values!=null){
                Guard(editable && req.values.Count is >=1 and <=4,"fixed local REAL scale required");
                foreach(var (key,v) in req.values){
                    Guard(double.IsFinite(v) && settings.Childs.Count(x=>x.RefName==key && x.ItemType.TypeName=="MasterSCADA.Scale.Var")==1,
                        "fixed local scale value required");
                    switch(key){
                        case "Hi" when ai.UseHi:ai.Hi=v;break;
                        case "HiHi" when ai.UseHiHi:ai.HiHi=v;break;
                        case "Lo" when ai.UseLo:ai.Lo=v;break;
                        case "LoLo" when ai.UseLoLo:ai.LoLo=v;break;
                        default:throw new Exception("Disabled or unsupported threshold");
                    }
                    changed=true;
                }
            }
            results.Add(new {id=it.Id,name=it.DisplayName,type=typ,kind,editable,dynamic,
                minimum=ai.Minimum,maximum=ai.Maximum,unit=ai.Unit,hysteresis=ai.Hysteresis,
                values=new {ai.LoLo,ai.Lo,ai.Hi,ai.HiHi},enabled=new {LoLo=ai.UseLoLo,Lo=ai.UseLo,Hi=ai.UseHi,HiHi=ai.UseHiHi},
                active_flags=new {LoLo=ai.ActiveLoLo,Lo=ai.ActiveLo,Hi=ai.ActiveHi,HiHi=ai.ActiveHiHi},
                priorities=new {LoLo=ai.LoLoPriority,Lo=ai.LoPriority,Hi=ai.HiPriority,HiHi=ai.HiHiPriority},
                messages=new {LoLo=ai.LoLoText,Lo=ai.LoText,Hi=ai.HiText,HiHi=ai.HiHiText},
                archive=svc.ArchiveTemplateType?.Id,links=links.ToArray()});
        }
        if(changed)tx.Commit();
        return results;
    }
}
