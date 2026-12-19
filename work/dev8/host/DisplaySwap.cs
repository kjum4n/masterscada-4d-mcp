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
record DisplayPatch(long terminal,long current_signal,long signal);
record DisplayBatch(long screen,DisplayPatch[] patches,bool verify);
partial class Probe {
    static object SwapDisplays(ItemInstance root,DisplayBatch batch,out bool changed){
        ItemInstance Get(long id)=>root.ProjectInstance.ItemById(id,RequestMode.WaitRequest);
        var screen=Get(batch.screen);
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        bool Local(ItemInstance item){
            for(int i=0;item!=null && i<64;i++,item=item.Parent)if(item.Id==tree.Id)return true;
            return false;
        }
        Guard(screen!=null && screen.ItemType.TypeName==WindowType && Local(screen),"expected local screen");
        var elements=screen.FindChildByRefNameSimple("Elements");
        var connections=screen.FindChildByRefNameSimple("Connections");
        var patches=batch.patches;
        Guard(patches.Length is >=1 and <=24 && patches.Select(x=>x.terminal).Distinct().Count()==patches.Length &&
              patches.Select(x=>x.current_signal).OrderBy(x=>x).SequenceEqual(patches.Select(x=>x.signal).OrderBy(x=>x)),
              "expected permutation of display sources");
        var actions=new List<Action>();
        var results=new List<object>();
        foreach(var change in patches){
            var field=Get(change.terminal);
            var widget=field?.Parent?.Parent;
            Guard(widget!=null && widget.ItemType.TypeName==UsageType && widget.Parent.Id==elements.Id &&
                field.Parent.Id==widget.FindChildByRefNameSimple("Parameters").Id &&
                field.RefName is "Designer.Layer.IsVisible" or "Designer.Font.Text","simple display input required");
            var edge=PenInput(field);
            var previous=PenSource(edge);
            var source=Get(change.signal);
            Guard(edge!=null && edge.ItemType.TypeName=="MasterSCADA.View.Connection" && edge.Parent.Id==connections.Id &&
                !edge.Childs.Any() && edge.FollowLink(SchemeLinks.OutLink,LinkDirection.Forward).Single().Id==field.Id &&
                !field.FollowLink(SchemeLinks.InLink,LinkDirection.Forward).Any(),"complex display connection");
            Guard(previous!=null && previous.Id==(batch.verify?change.signal:change.current_signal) &&
                source!=null && Local(previous) && Local(source),"display source mismatch");
            var typ=source.GetService<ValueTypeService>().ValueTypeString;
            Guard(previous.GetService<ValueTypeService>().ValueTypeString==typ &&
                (typ=="BOOL" || (field.RefName=="Designer.Font.Text" && typ is "STRING" or "REAL" or "DINT" or "INT")),
                "incompatible display type");
            results.Add(new {widget=widget.Id,terminal=field.Id,property=field.RefName,type=typ,signal=source.Id});
            if(!batch.verify && source.Id!=previous.Id)actions.Add(()=>{
                Guard(CreateViewLinkService.Connect(field,source,true,null,true,false),"editor refused display source");
                edge.GetService<LinksManagementService>().DeleteLink(SchemeLinks.InLink,previous,LinkDirection.Backward);
                Guard(PenSource(PenInput(field))?.Id==source.Id,"display input mismatch");
            });
        }
        changed=actions.Count!=0;
        if(changed){
            using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Offline display source permutation");
            foreach(var action in actions)action();
            tx.Commit();
        }
        return results;
    }
}
