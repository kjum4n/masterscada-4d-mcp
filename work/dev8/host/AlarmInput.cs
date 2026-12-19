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

record AlarmDefinition(long source,string name,string message,int severity);
record AlarmInput(long[] ids,AlarmDefinition[] definitions);
partial class Probe {
    static object ConfigureAlarms(ItemInstance root,AlarmInput req,out bool changed){
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        ItemInstance Get(long id)=>root.ProjectInstance.ItemById(id,RequestMode.WaitRequest);
        bool Local(ItemInstance x){
            for(int k=0;x!=null && k<64;k++,x=x.Parent)if(x.Id==tree.Id)return true;
            return false;
        }
        object Read(ItemInstance it){
            Guard(it!=null && Local(it) && it.ItemType.TypeName==AlarmUse,"expected local alarm");
            var input=it.FindChildByRefNameSimple("Active");
            var providers=input==null?Array.Empty<ItemInstance>():Providers(input).ToArray();
            Guard(providers.Length<=8,"complex alarm input");
            var connections=providers.Select(p=>new {id=p.Id,name=p.DisplayName,parent=p.Parent?.Id,type=p.ItemType.TypeName}).ToArray();
            return new {id=it.Id,name=it.DisplayName,owner=it.Parent.Parent.Parent.Id,providers=connections,
                message=ReadDesignValue(it,"@Message"),severity=ReadDesignValue(it,"@Severity"),
                dynamic_message=DynamicField(it,"@Message"),dynamic_severity=DynamicField(it,"@Severity")};
        }
        changed=false;
        if(req.ids!=null){
            Guard(req.definitions==null && req.ids.Length is >=1 and <=48,"read selection");
            return req.ids.Select(x=>Read(Get(x))).ToArray();
        }
        Guard(req.definitions.Length is >=1 and <=24,"select up to 24 alarms");
        var result=new List<object>();
        var touched=new HashSet<(long,string)>();
        foreach(var d in req.definitions){
            var src=Get(d.source);
            Guard(src!=null && src.ItemType.TypeName==Attr && src.Parent?.ItemType.TypeName==Obj && Local(src)
                && src.GetService<ValueTypeService>().ValueTypeString=="BOOL","local BOOL attribute required");
            var owner=src.Parent;
            Guard(touched.Add((owner.Id,d.name.ToUpperInvariant())),"duplicate local alarm name");
            var resources=owner.FindChildByRefNameSimple("Resources");
            var container=resources.Childs.SingleOrDefault(x=>x.ItemType.TypeName=="MasterSCADA.AlarmUsages");
            var item=container?.Childs.SingleOrDefault(x=>string.Equals(x.DisplayName,d.name,StringComparison.OrdinalIgnoreCase));
            bool created=item==null;
            if(created){
                var convert=typeof(MasterSCADA.Scripts.Model.ObjectItem).Assembly.GetType("MasterSCADA.Scripts.Model.ItemConverter",true).GetMethod("GetItem",BindingFlags.Static|BindingFlags.Public);
                var model=(MasterSCADA.Scripts.Model.ObjectItem)convert.Invoke(null,new object[]{owner});
                using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Offline boolean alarm");
                item=model.AddAlarm(d.name).ItemInstance;
                Guard(item!=null && item.ItemType.TypeName==AlarmUse,"unexpected alarm type");
                item.DisplayName=d.name;
                var input=item.FindChildByRefNameSimple("Active");
                Guard(input!=null && !Providers(input).Any(),"unexpected alarm input");
                input.GetService<LinksManagementService>().SetLink(SchemeLinks.ReadValue,src,LinkDirection.Forward);
                SetDesign(item,"@Message",JsonSerializer.SerializeToElement(d.message));
                SetDesign(item,"@Severity",JsonSerializer.SerializeToElement(d.severity));
                tx.Commit();
                changed=true;
            }
            Guard(item.DisplayName==d.name && item.ItemType.TypeName==AlarmUse && item.Parent.Parent.Parent.Id==owner.Id,"alarm identity mismatch");
            var active=item.FindChildByRefNameSimple("Active");
            Guard(active!=null && Providers(active).Select(x=>x.Id).SequenceEqual(new[]{d.source}) &&
                !DynamicField(item,"@Message") && !DynamicField(item,"@Severity") &&
                Equals(ReadDesignValue(item,"@Message"),d.message) && Convert.ToInt32(ReadDesignValue(item,"@Severity"))==d.severity,
                "alarm exists with different settings or provider");
            result.Add(new {created,alarm=Read(item)});
        }
        return result;
    }
}
