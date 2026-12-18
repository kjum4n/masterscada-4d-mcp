using System;
using System.Linq;
using System.Collections.Generic;
using InSAT.Framework.Core.DataModel.Instances;
using InSAT.Framework.Core.Common;
using InSAT.Framework.Core.Services.Item.LinksManagement;
using MasterSCADA.Scheme.Common;
using MasterSCADA.Scheme.Services;
using MasterSCADA.Scheme.Services.ValueType;
using MasterSCADA.Scheme.Types;

record ArmPart(long source,string mode);
record Position(long id,int x,int y);
record Alter(long program_id,string op,long target,long? source,string block,int? constant,int? x,int? y,string mode,int? pt_ms=null,int? pv=null,ArmPart[][] branches=null,Position[] positions=null);

partial class Probe {
    static void AlterGraph(ItemInstance pou, ItemInstance scheme, ItemInstance links, ItemInstance box, Alter[] ops){
        var pins=box.Childs.ToDictionary(x=>x.Id);
        if(ops.All(o=>o.op is "tune" or "layout" or "insert_branch" or "add_arm" or "remove_arm" or "remove_branch")){
            AdvancedGraph(pou,scheme,pins,ops);
            return;
        }
        if(pou.ItemType.TypeName==Prefix+"ProgramLD"){
            IEnumerable<ItemInstance> Walk(ItemInstance parent){
                foreach(var x in parent.Childs){
                    if(x.ItemType.TypeName is Prefix+"Contact" or Prefix+"Coil")yield return x;
                    if(x.ItemType.TypeName is Prefix+"PowerBranch" or Prefix+"PowerLine")
                        foreach(var nested in Walk(x))yield return nested;
                }
            }
            var devices=Walk(scheme).ToDictionary(x=>x.Id);
            foreach(var op in ops){
                var item=devices[op.target];
                var line=item.Parent;
                Guard(line.ItemType.TypeName==Prefix+"PowerLine","expected ladder line");
                if(op.op=="remove_contact"){
                    Guard(item.ItemType.TypeName==Prefix+"Contact" &&
                          line.Childs.Any(x=>x.Id!=item.Id && x.ItemType.TypeName is Prefix+"Contact" or Prefix+"PowerBranch"),"empty line");
                    item.ManagementService.Delete(false);
                    continue;
                }
                var pin=pins[op.source.Value];
                Guard(pin.GetService<ValueTypeService>().ValueTypeString=="BOOL","boolean pin required");
                if(op.op=="insert_contact"){
                    var prev=line.Childs.OrderBy(p=>p.SiblingIndex).TakeWhile(p=>p.Id!=item.Id).LastOrDefault();
                    var n=line.ManagementService.InsertInheritedCopy(pin,GType("Contact"),CommonLinks.Reference,null,null,null);
                    n.SetProperty(Prefix+"ContactType",Enum.Parse<ContactType>(op.mode));
                    line.ManagementService.SetChildSiblingIndex(n,prev,0,false);
                }else{
                    Guard(op.op=="rebind","expected ladder operation");
                    var old=item.FollowLink(CommonLinks.Reference,LinkDirection.Forward).Single();
                    var svc=item.GetService<LinksManagementService>();
                    svc.SetLink(CommonLinks.Reference,pin,LinkDirection.Forward);
                    CheckReference(item,pin);
                }
            }
            return;
        }
        var nodes=scheme.Childs.ToDictionary(u=>u.Id);
        var edges=links.Childs.ToDictionary(c=>c.Id);
        var source=new Dictionary<long,ItemInstance>();
        var pairs=edges.ToDictionary(k=>k.Key,k=>{
            var service=k.Value.GetService<ItemConnectionService>();
            var a=service.Source;var b=service.Target;
            source[a.Id]=a;
            return (a,b);
        });
        foreach(var pin in pins.Values)if(pin.GetPropertyValue("MasterSCADA.Var.AccessType")?.ToString()=="Input")source[pin.Id]=pin;
        foreach(var u in nodes.Values){
            var ports=u.FindChildByRefNameSimple("Parameters");
            if(ports!=null)foreach(var p in ports.Childs)
                if(p.GetPropertyValue("MasterSCADA.Var.AccessType")?.ToString()=="Output")source[p.Id]=p;
        }
        void Connect(ItemInstance a,ItemInstance b){
            Guard(ConnectionsHelper.CreateAndSetLink(a,b,null,true,null,out var edge,true) && edge!=null,"wire creation");
        }
        foreach(var op in ops.Where(o=>o.op=="rewire"))edges[op.target].ManagementService.Delete(false);
        foreach(var op in ops){
            if(op.op=="rewire"){
                Connect(source[op.source.Value],pairs[op.target].b);
            }else if(op.op=="insert_block"){
                Guard(op.block is "DIV" or "MUL" or "ADD" or "SUB" or "NOT","block type");
                Guard(op.x is >=0 and <=10000 && op.y is >=0 and <=10000,"position");
                var lib=scheme.ProjectInstance.RootItem.FindChildByRefNameSimple("LibraryRoot").FindChildByRefNameSimple("MainLibrary");
                var tpl=lib.Childs.SelectMany(x=>x.Childs).SelectMany(g=>g.Childs)
                    .Single(t=>t.ItemType.TypeName==Prefix+"FB."+op.block);
                var (a,b)=pairs[op.target];
                edges[op.target].ManagementService.Delete(false);
                var node=scheme.ManagementService.InsertByCondition(tpl);
                CheckReference(node,tpl);
                node.SetProperty("Designer.Layout.X",(double)op.x.Value);
                node.SetProperty("Designer.Layout.Y",(double)op.y.Value);
                var ports=node.FindChildByRefNameSimple("Parameters").Childs;
                if(op.block!="NOT"){
                    Guard(op.constant is >=1 and <=600000,"positive literal");
                    ports.Single(p=>p.DisplayName=="IN2").SetProperty("MasterSCADA.Var.InitialValue",op.constant.Value.ToString(System.Globalization.CultureInfo.InvariantCulture));
                }
                Connect(a,ports.Single(p=>p.DisplayName==(op.block=="NOT"?"IN":"IN1")));
                Connect(ports.Single(p=>p.DisplayName=="Q"),b);
            }else{
                Guard(op.op=="remove_block","unexpected operation");
                var node=nodes[op.target];
                var tpl=node.FollowLink(CommonLinks.Reference,LinkDirection.Forward).Single();
                Guard(tpl.ItemType.TypeName is Prefix+"FB.ADD" or Prefix+"FB.SUB" or Prefix+"FB.MUL" or Prefix+"FB.DIV" or Prefix+"FB.NOT","bypass type");
                var ports=node.FindChildByRefNameSimple("Parameters").Childs.Select(p=>p.Id).ToHashSet();
                var into=pairs.Single(k=>ports.Contains(k.Value.b.Id));
                var outputs=pairs.Where(k=>ports.Contains(k.Value.a.Id)).ToArray();
                Guard(outputs.Length>0 && outputs.All(o=>o.Value.a.DisplayName=="Q") && into.Value.b.DisplayName is "IN1" or "IN","bypass pins");
                edges[into.Key].ManagementService.Delete(false);
                foreach(var o in outputs)edges[o.Key].ManagementService.Delete(false);
                node.ManagementService.Delete(false);
                foreach(var o in outputs)Connect(into.Value.a,o.Value.b);
            }
        }
    }
}
