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
record PenChange(string action,long trend,long source,long? pen=null);

partial class Probe {
    // Explicit room for a single, simple typed binding in a local object.
    static object ResizePen(ItemInstance root,PenChange req) {
        ItemInstance Get(long id)=>root.ProjectInstance.ItemById(id,RequestMode.WaitRequest);
        var trend=Get(req.trend);
        Guard(trend!=null && DesignKind(trend)=="trend","trend required");
        bool discrete=Widget(trend)=="Дискретный тренд";
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        var src=Get(req.source);
        Guard(src!=null && src.ItemType.TypeName==Attr && src.Parent?.ItemType.TypeName==Obj &&
            (discrete?src.GetService<ValueTypeService>().ValueTypeString=="BOOL":
             src.GetService<ValueTypeService>().ValueTypeString is "REAL" or "LREAL"),"expected a matching local BOOL or REAL/LREAL attribute");
        bool Below(ItemInstance it,ItemInstance parent){
            for(int i=0;it!=null && i<64;it=it.Parent,i++)if(it.Id==parent.Id)return true;
            return false;
        }
        Guard(tree!=null && Below(src,tree) && Below(trend,src.Parent),"source and trend must share a local object");
        var data=trend.Childs.Single(c=>c.ItemType.TypeName=="MasterSCADA.View.ViewUsageParameters").Childs.Single(c=>c.RefName=="PensData");
        var all=data.Childs.OrderBy(x=>x.SiblingIndex).ToArray();
        Guard(all.Length is >0 and <=48 && all.All(IsPen),"expected an existing pen list");
        var read=new DesignRequest(Array.Empty<DesignNode>(),trend_id:req.trend);
        var before=DesignStep(root,read,out _);
        long id;
        using(var tx=root.ProjectInstance.ActionManager.CreateTransaction("Offline trend pen")){
            if(req.action=="append"){
                Guard(req.pen==null && all.Length<48,"append limit");
                Guard(all.All(x=>PenSource(PenInput(RefField(x)))?.Id!=src.Id),"duplicate pen source");
                var added=data.ManagementService.InsertChild(SchemeTypes.ArrayField);
                Guard(added!=null && IsPen(added),"cannot insert pen");
                var pin=RefField(added);
                Guard(CreateViewLinkService.Connect(pin,src,true,null,true,false),"pen binding refused");
                Guard(PenSource(PenInput(pin))?.Id==src.Id,"new source mismatch");
                id=added.Id;
            }else{
                Guard(req.action=="remove" && all.Length>1 && req.pen==all.Last().Id,"only the final pen of a multi-pen trend can be removed");
                var last=all.Last();
                id=last.Id;
                var pin=RefField(last);
                var edge=PenInput(pin);
                Guard(edge!=null && PenSource(edge)?.Id==src.Id && edge.ItemType.TypeName=="MasterSCADA.View.Connection" &&
                    !edge.Childs.Any() && edge.FollowLink(SchemeLinks.OutLink,LinkDirection.Forward).Single().Id==pin.Id,"expected source or connection mismatch");
                var keys=new[]{"Designer.Element.Stroke","ReferenceParameter","DrawConstant","Designer.Layer.IsVisible"};
                if(!discrete)keys=keys.Concat(new[]{"MinY","MaxY","YAxisLabel","Designer.Element.BorderStyle","Unit","YFormat","TickCountY",
                    "Thickness","LineJoin","Autoscale","PointType","PointSize","Отображать ось значений","Главное перо в группе","Название группы"}).ToArray();
                Guard(last.Childs.Count()==keys.Length && last.Childs.All(c=>keys.Contains(c.RefName.Trim()) && !c.Childs.Any()),"extended pen");
                foreach(var it in last.Childs.Prepend(last).Append(edge))
                    foreach(var link in TypesManager.Instance.LinkTypes){
                        if(link.TypeName is "Own" or "MasterSCADA.HasType")continue;
                        foreach(var direction in new[]{LinkDirection.Forward,LinkDirection.Backward})
                            foreach(var dest in it.FollowLink(link,direction))
                                Guard((it.Id==pin.Id && link.TypeName==SchemeLinks.OutLink.TypeName && dest.Id==edge.Id) ||
                                    (it.Id==edge.Id && ((link.TypeName==SchemeLinks.InLink.TypeName && dest.Id==src.Id) ||
                                      (link.TypeName==SchemeLinks.OutLink.TypeName && dest.Id==pin.Id))),"additional connection; removal refused");
                    }
                edge.ManagementService.Delete(false);
                last.ManagementService.Delete(false);
            }
            Guard(data.Childs.Count()==all.Length+(req.action=="append"?1:-1),"unexpected pen count");
            tx.Commit();
        }
        var after=DesignStep(root,read,out _);
        return new {before,after,id};
    }
}
