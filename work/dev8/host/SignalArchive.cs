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
record ArchiveChoice(long id,bool? enabled=null,long? template=null,bool? expected_enabled=null,long? expected_template=null);
partial class Probe {
    static object SignalArchive(ItemInstance root,ArchiveChoice[] requests,out bool changed,long? equipment=null){
        Guard(requests.Length is >=1 and <=48 && requests.Select(x=>x.id).Distinct().Count()==requests.Length,"archive selection");
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        var library=Library(root,"ProjectLibrary");
        bool Under(ItemInstance x,ItemInstance owner){
            for(int i=0;x!=null && i<64;i++,x=x.Parent)
                if(x.Id==owner.Id)return true;
            return false;
        }
        var all=requests.ToList();
        var allowed=new HashSet<long>();
        if(equipment.HasValue){
            var template=Templates(library).Single(x=>x.Id==equipment.Value);
            var instances=DirectInstances(template);
            Guard(!template.FollowLink(CommonLinks.Reference,LinkDirection.Forward).Any() &&
                  requests.Length<=16 && instances.Length<=128 && (instances.Length+1)*requests.Length<=256 &&
                  instances.All(i=>LocalOwner(i.Parent,tree)),"expected local instances within archive limit");
            foreach(var req in requests){
                var attr=template.Childs.Single(c=>c.Id==req.id && c.ItemType.TypeName==Attr);
                var kind=attr.GetService<ValueTypeService>().ValueTypeString;
                Guard(ScalarAsset(kind) && allowed.Add(attr.Id),"unique scalar template parameter required");
                foreach(var inst in instances){
                    var field=inst.Childs.Single(x=>x.ItemType.TypeName==Attr && x.DisplayName==attr.DisplayName);
                    Guard(field.GetService<ValueTypeService>().ValueTypeString==kind && allowed.Add(field.Id),"different parameter type");
                    all.Add(req with{id=field.Id});
                }
            }
        }
        bool instanceRead=!equipment.HasValue && requests.All(x=>x.enabled==null);
        ItemInstance Local(long id){
            var it=root.ProjectInstance.ItemById(id,RequestMode.WaitRequest);
            Guard(it!=null && it.ItemType.TypeName==Attr && (equipment.HasValue?allowed.Contains(id):(it.Parent?.ItemType.TypeName==Obj || (instanceRead && it.Parent?.ItemType.TypeName==InstanceType)) && Under(it,tree)),"expected a local object attribute");
            return it;
        }
        object Read(ArchiveChoice req){
            var it=Local(req.id);
            var svc=it.GetService<ScaleTypeService>();
            Guard(svc!=null,"no archive service");
            var arc=svc.ArchiveTemplateType;
            var links=new SortedSet<string>();
            foreach(var link in new[]{CommonLinks.Reference,SchemeLinks.ReadValue,SchemeLinks.InLink,SchemeLinks.OutLink})
                foreach(var dir in new[]{LinkDirection.Forward,LinkDirection.Backward})
                    foreach(var dest in it.FollowLink(link,dir))links.Add($"{link.TypeName}/{dir}/{dest.Id}");
            Guard(links.Count<=2048,"too many signal links");
            return new {id=it.Id,name=it.DisplayName,parent=it.Parent.Id,type=it.GetService<ValueTypeService>().ValueTypeString,
                enabled=Convert.ToBoolean(it.GetPropertyValue("MasterSCADA.Var.Historizing")),template=arc?.Id??0,
                template_name=arc?.DisplayName,local_template=arc!=null && Under(arc,library),links=links.ToArray()};
        }
        var before=all.Select(Read).ToArray();
        bool edit=requests[0].enabled.HasValue;
        changed=false;
        using var tx=edit?root.ProjectInstance.ActionManager.CreateTransaction("Offline archive selection"):null;
        foreach(var req in requests){
            Guard(req.enabled.HasValue==edit,"mixed request");
            if(!edit)continue;
            var it=Local(req.id);
            var svc=it.GetService<ScaleTypeService>();
            var arc=svc.ArchiveTemplateType;
            var current=Convert.ToBoolean(it.GetPropertyValue("MasterSCADA.Var.Historizing"));
            Guard(req.expected_enabled==current && req.expected_template==(arc?.Id??0),"archive precondition mismatch");
            Guard(it.GetService<ValueTypeService>().ValueTypeString is "BOOL" or "REAL" or "LREAL" or "INT" or "DINT","unsupported type");
            Guard(arc==null || Under(arc,library),"external archive template");
            if(req.template.HasValue){
                var dst=root.ProjectInstance.ItemById(req.template.Value,RequestMode.WaitRequest);
                Guard(req.enabled.Value && dst!=null && dst.ItemType.TypeName==HistoryType && Under(dst,library),"local archive template required");
                if(arc?.Id!=dst.Id){svc.ArchiveTemplateType=dst;changed=true;}
            }
            if(req.enabled.Value)Guard(svc.ArchiveTemplateType!=null,"select template before enabling");
            if(current!=req.enabled.Value){
                it.SetProperty("MasterSCADA.Var.Historizing",req.enabled.Value);
                changed=true;
            }
        }
        var after=all.Select(Read).ToArray();
        if(changed)tx.Commit();
        return new{before,after,changed};
    }
}
