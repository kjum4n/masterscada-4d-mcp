using System;
using System.Collections.Generic;
using System.Linq;
using InSAT.Framework.Core.DataModel.Instances;
using InSAT.Framework.Core.DataModel.Types;
using InSAT.Framework.Core.Common;
using InSAT.Framework.Core.Services.Item.LinksManagement;
using MasterSCADA.Scheme.Common;
using MasterSCADA.Scheme.Services.ValueType;

using MasterSCADA.Scheme.Services;
using MasterSCADA.Scheme.Types;
record GBlock(string name,string type,int x,int y,int? pt_ms,int? pv,string constant=null);
record GWire(string source,string target);
record GPart(string variable,string mode,GPart[][] branches);
record GRung(GPart[] parts,string coil,string mode);
record GraphSpec(string language,string name,string[] inputs,string[] outputs,GBlock[] blocks,GWire[] wires,GRung[] rungs);

partial class Probe {
    static ItemType GType(string name)=>TypesManager.Instance.GetItemType(Prefix+name);
    static void Guard(bool ok,string reason){
        if(!ok)throw new Exception("Diagram: "+reason);
    }
    static (object,bool) Graph(ItemInstance root,Step step,bool verify){
        var spec=step.graph;
        var owner=Resolve(root,step.parent);
        Guard(step.parent.Length==1 && owner.ItemType.TypeName==Obj,"dedicated object required");
        var kind=Prefix+(spec.language=="LAD"?"ProgramLD":"ProgramFBD");
        var group=owner.FindChildByRefNameSimple("Resources").Childs.FirstOrDefault(x=>x.ItemType.TypeName==Prefix+"Programs");
        var pou=group==null?null:Find(group,spec.name,kind);
        bool create=pou==null;
        using var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("MCP diagram");
        if(create){
            Guard(!verify && step.previous==null,"program missing");
            pou=owner.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(kind));
            pou.DisplayName=spec.name;
        }else Guard(verify || step.previous!=null,"program already exists");
        var box=pou.FindChildByRefNameSimple("Parameters");
        var scheme=pou.FindChildByRefNameSimple("Scheme");
        var links=pou.FindChildByRefNameSimple("Connections");
        var slots=new Dictionary<string,ItemInstance>();
        var pins=new List<object>();
        foreach(string key in spec.inputs.Concat(spec.outputs)){
            var attr=Find(owner,key,Attr);
            var input=spec.inputs.Contains(key);
            var numeric=!input && spec.wires.Any(w=>w.target==key && w.source.EndsWith(".CV",StringComparison.Ordinal));
            var math=spec.blocks.Any(b=>b.constant!=null);
            var conversion=spec.blocks.Any(b=>b.type=="LREAL_TO_LINT");
            var typ=conversion?(input?"LREAL":"LINT"):math?(input?"LINT":"LREAL"):numeric?"INT":"BOOL";
            var initial=math || numeric?"0":"False";
            var pin=Find(box,key,Prefix+"Param");
            if(create){
                pin=box.ManagementService.InsertAutoChild(GType("Param"));
                pin.DisplayName=key;
                pin.SetProperty("MasterSCADA.Var.AccessType",input?0:1);
                var val=pin.GetService<ValueTypeService>();
                val.ValueTypeString=typ;val.ValueString=initial;
                (input?pin:attr).GetService<LinksManagementService>().SetLink(SchemeLinks.ReadValue,input?attr:pin,LinkDirection.Forward);
            }
            Guard(pin!=null && Convert.ToInt32(pin.GetPropertyValue("MasterSCADA.Var.AccessType"))==(input?0:1),"pin "+key);
            Check(pin,new Tag(key,typ,initial));
            Guard(Providers(input?pin:attr).SingleOrDefault()?.Id==(input?attr:pin).Id,"parameter link "+key);
            slots.Add(key,pin);
            pins.Add(new{name=key,type=typ,direction=input?"input":"output",pin_id=pin.Id,attribute_id=attr.Id});
        }
        object Read(GraphSpec s,bool write){
            if(s.language=="FBD" || s.blocks.Length>0)return Gates(s,scheme,links,slots,write);
            return Ladder(s,scheme,slots,write);
        }
        bool partialEdit=false;
        if(!verify && !create){
            Read(step.previous,false);
            if(spec.blocks.Length>0 && PartialEligible(step.previous,spec)){
                partialEdit=true;
                PatchGates(step.previous,spec,scheme,links);
            }else if(spec.language=="FBD"){
                foreach(var c in links.Childs.ToArray())c.ManagementService.Delete(false);
                foreach(var b in scheme.Childs.ToArray())b.ManagementService.Delete(false);
                foreach(var decl in pou.FindChildByRefNameSimple("Declarations").Childs.ToArray())decl.ManagementService.Delete(false);
            }else{
                Guard(step.previous.blocks.Length==0 && spec.blocks.Length==0,"keep LD block rows stable");
                foreach(var line in scheme.Childs.Skip(1).ToArray())line.ManagementService.Delete(false);
                foreach(var child in scheme.Childs.First().Childs.ToArray())child.ManagementService.Delete(false);
            }
        }
        var diagram=partialEdit?Gates(spec,scheme,links,slots,true,true):Read(spec,!verify);
        if(!verify)tx.Commit();
        return(new{kind,id=pou.Id,pins,diagram,created=create,partialEdit},!verify);
    }

    static bool Basic(GBlock b)=>b.type is "AND" or "OR" or "NOT" or "XOR" or "DIV" or "MUL" or "ADD" or "SUB" or "LREAL_TO_LINT";
    static bool PartialEligible(GraphSpec old,GraphSpec next)=>
        old.blocks.Select(b=>b.name).SequenceEqual(next.blocks.Select(b=>b.name)) &&
        old.blocks.Zip(next.blocks).All(p=>(p.First.type==p.Second.type && (!Basic(p.First) || p.First==p.Second)) || (!Basic(p.First) && !Basic(p.Second)));
    static ItemInstance Usage(ItemInstance scheme,ItemInstance declaration)=>
        (scheme.ItemType.TypeName==Prefix+"POUAlgoritm.LD" ? scheme.Childs.SelectMany(x=>x.Childs) : scheme.Childs.AsEnumerable()).SingleOrDefault(u=>u.FollowLink(CommonLinks.Reference,LinkDirection.Forward).SingleOrDefault()?.Id==declaration.Id);

    static void PatchGates(GraphSpec old,GraphSpec next,ItemInstance scheme,ItemInstance links){
        var decls=scheme.Parent.FindChildByRefNameSimple("Declarations");
        var changed=old.blocks.Zip(next.blocks).Where(p=>p.First.type!=p.Second.type).Select(p=>p.First.name).ToHashSet();
        var pending=old.wires.Where(w=>!next.wires.Contains(w) || changed.Contains(w.source.Split('.')[0])
                                    || changed.Contains(w.target.Split('.')[0])).ToList();
        // Use the validated earlier endpoints, never an untrusted project ID.
        var endpoints=new Dictionary<string,long>();
        var box=scheme.Parent.FindChildByRefNameSimple("Parameters");
        foreach(var k in old.inputs.Concat(old.outputs))endpoints.Add(k,Find(box,k,Prefix+"Param").Id);
        foreach(var b in old.blocks){
            var u=Basic(b)?scheme.Childs.Single(x=>x.ItemType.TypeName==Prefix+"POUTypeUsage" &&
                    Convert.ToDouble(x.GetPropertyValue("Designer.Layout.X"))==b.x && Convert.ToDouble(x.GetPropertyValue("Designer.Layout.Y"))==b.y)
                :Usage(scheme,Find(decls,b.name,Prefix+"POUTypeDeclaration"));
            foreach(var pin in u.FindChildByRefNameSimple("Parameters").Childs)endpoints.Add(b.name+"."+pin.DisplayName,pin.Id);
        }
        foreach(var w in pending){
            var edge=links.Childs.Single(x=>{
                var svc=x.GetService<ItemConnectionService>();
                return svc.Source?.Id==endpoints[w.source] && svc.Target?.Id==endpoints[w.target];
            });
            edge.ManagementService.Delete(false);
        }
        foreach(var key in changed){
            var d=Find(decls,key,Prefix+"POUTypeDeclaration");
            Usage(scheme,d).ManagementService.Delete(false);
            if(decls.Childs.Any(x=>x.Id==d.Id))d.ManagementService.Delete(false);
        }
    }

    static object Gates(GraphSpec s,ItemInstance scheme,ItemInstance links,Dictionary<string,ItemInstance> slots,bool write,bool patch=false){
        var lib=scheme.ProjectInstance.RootItem.FindChildByRefNameSimple("LibraryRoot").FindChildByRefNameSimple("MainLibrary");
        var group=lib.Childs.Single(x=>x.Id==2947).Childs.Single(x=>x.Id==244);
        var fbs=lib.Childs.Single(x=>x.Id==3049).Childs.SelectMany(x=>x.Childs);
        var declarations=scheme.Parent.FindChildByRefNameSimple("Declarations");
        bool ladder=s.language=="LAD";
        var nodes=new List<object>();
        var order=new List<ItemInstance>();
        var signals=new Dictionary<string,ItemInstance>(slots);
        foreach(var b in s.blocks){
            var pool=b.type=="LREAL_TO_LINT"?lib.Childs.Single(x=>x.Id==2947).Childs.SelectMany(x=>x.Childs).SelectMany(x=>x.Childs):b.constant==null?group.Childs.Concat(fbs):lib.Childs.Single(x=>x.Id==2947).Childs.SelectMany(x=>x.Childs);
            var tpl=pool.Single(t=>t.ItemType.TypeName==Prefix+"FB."+b.type);
            ItemInstance anchor=tpl;
            if(!Basic(b)){
                anchor=Find(declarations,b.name,Prefix+"POUTypeDeclaration");
                if(write && anchor==null){
                    anchor=declarations.ManagementService.InsertInheritedCopy(tpl,GType("POUTypeDeclaration"),CommonLinks.Reference,null,null,null);
                    anchor.DisplayName=b.name;
                    anchor.SetProperty("MasterSCADA.Var.Type",b.type);
                }
                CheckReference(anchor,tpl);
            }
            var holder=scheme;
            if(ladder){
                if(write && nodes.Count>=scheme.Childs.Count()){
                    holder=scheme.ManagementService.InsertChild(GType("PowerLine"));
                    scheme.ManagementService.SetChildSiblingIndex(holder,order.Last(),0,false);
                }else holder=scheme.Childs.OrderBy(x=>x.SiblingIndex).ElementAt(nodes.Count);
                order.Add(holder);
            }
            var u=Basic(b)?scheme.Childs.FirstOrDefault(x=>
                    Convert.ToDouble(x.GetPropertyValue("Designer.Layout.X"))==b.x &&
                    Convert.ToDouble(x.GetPropertyValue("Designer.Layout.Y"))==b.y):Usage(scheme,anchor);
            bool insert=write && u==null;
            if(insert)u=holder.ManagementService.InsertByCondition(anchor);
            Guard(u!=null && u.ItemType.TypeName==Prefix+(ladder?"POUTypeUsage.LD":"POUTypeUsage"),"gate "+b.name);
            if(ladder)Guard(holder.Childs.Single().Id==u.Id,"LD line "+b.name);
            CheckReference(u,anchor);
            var plist=u.FindChildByRefNameSimple("Parameters").Childs;
            if(b.constant!=null){
                Guard(!ladder && b.type is "DIV" or "MUL" or "ADD" or "SUB" && int.TryParse(b.constant,out int val) && val>=1 && val<=600000,"math constant");
                var p=plist.Single(t=>t.DisplayName=="IN2");
                if(write)p.SetProperty("MasterSCADA.Var.InitialValue",b.constant);
                Guard(p.GetPropertyValue("MasterSCADA.Var.InitialValue")?.ToString()==b.constant,"math input");
            }
            if(b.pt_ms.HasValue){
                var pt=plist.Single(t=>t.DisplayName=="PT").GetService<ValueTypeService>();
                if(write && pt.ValueString!="T#"+b.pt_ms+"ms")pt.ValueString="T#"+b.pt_ms+"ms";
                Guard(pt.ValueTypeString=="TIME" && pt.ValueString=="T#"+b.pt_ms+"ms","timer preset "+b.name);
            }
            if(b.pv.HasValue){
                var pv=plist.Single(t=>t.DisplayName=="PV").GetService<ValueTypeService>();
                var expected=b.pv.Value.ToString(System.Globalization.CultureInfo.InvariantCulture);
                if(write && pv.ValueString!=expected)pv.ValueString=expected;
                Guard(pv.ValueTypeString=="INT" && pv.ValueString==expected,"counter preset "+b.name+" "+pv.ValueTypeString+" "+pv.ValueString);
            }
            if(!ladder)foreach(var xy in new[]{("Designer.Layout.X",b.x),("Designer.Layout.Y",b.y)}){
                if(write && (insert || Convert.ToDouble(u.GetPropertyValue(xy.Item1))!=xy.Item2))u.SetProperty(xy.Item1,(double)xy.Item2);
                Guard(Convert.ToDouble(u.GetPropertyValue(xy.Item1))==xy.Item2,"position "+b.name);
            }
            foreach(var p in u.FindChildByRefNameSimple("Parameters").Childs)
                signals.Add(b.name+"."+p.DisplayName,p);
            nodes.Add(new{b.name,b.type,b.x,b.y,b.pt_ms,b.pv,id=u.Id,template_id=tpl.Id,declaration_id=anchor.Id,ports=plist.Select(t=>new{t.DisplayName,id=t.Id}).ToArray()});
        }
        Guard(scheme.Childs.Count()==s.blocks.Length,"unexpected gate count");
        Guard(declarations.Childs.Count()==s.blocks.Count(n=>!Basic(n)),"unmanaged declarations");
        var edges=new List<object>();
        foreach(var w in s.wires){
            var a=signals[w.source];var b=signals[w.target];
            var conn=links.Childs.SingleOrDefault(x=>{
                var service=x.GetService<ItemConnectionService>();
                return service.Source?.Id==a.Id && service.Target?.Id==b.Id;
            });
            if(write && conn==null)Guard(ConnectionsHelper.CreateAndSetLink(a,b,null,true,null,out conn,true) && conn!=null,"link "+w.target);
            Guard(conn!=null,"missing wire "+w.source+" to "+w.target);
            edges.Add(new{w.source,w.target,id=conn.Id,source_id=a.Id,target_id=b.Id});
        }
        Guard(links.Childs.Count()==s.wires.Length,"unexpected wire count");
        return new{blocks=nodes,wires=edges};
    }

    static object Ladder(GraphSpec s,ItemInstance scheme,Dictionary<string,ItemInstance> slots,bool write){
        var rows=new List<object>();
        var order=new List<ItemInstance>();
        object Device(ItemInstance line,int pos,string variable,string mode,bool coil){
            var tag=coil?"Coil":"Contact";
            var source=slots[variable];
            var item=write?line.ManagementService.InsertInheritedCopy(source,GType(tag),CommonLinks.Reference,null,null,null):line.Childs.OrderBy(x=>x.SiblingIndex).ElementAt(pos);
            Guard(item!=null && item.ItemType.TypeName==Prefix+tag,"element "+variable+" on "+line.Id+" at "+pos+" writing="+write+" actual "+item?.ItemType.TypeName+" expected "+tag);
            CheckReference(item,source);
            string key=Prefix+tag+"Type";
            object value=coil?(object)Enum.Parse<CoilType>(mode):Enum.Parse<ContactType>(mode);
            if(write)item.SetProperty(key,value);
            Guard(item.GetPropertyValue(key).ToString()==mode,"modifier "+variable);
            return new{variable,mode,id=item.Id,pin_id=source.Id};
        }
        object[] Parts(ItemInstance line,GPart[] parts,bool top){
            var items=new List<object>();
            foreach(var part in parts){
                if(part.branches==null)items.Add(Device(line,items.Count,part.variable,part.mode,false));
                else{
                    var fork=write?line.ManagementService.InsertChild(GType("PowerBranch")):line.Childs.OrderBy(x=>x.SiblingIndex).ElementAt(items.Count);
                    Guard(fork.ItemType.TypeName==Prefix+"PowerBranch","parallel branch");
                    var branches=new List<object>();
                    foreach(var arm in part.branches){
                        var sub=write && branches.Count>=fork.Childs.Count()?fork.ManagementService.InsertChild(GType("PowerLine")):fork.Childs.OrderBy(x=>x.SiblingIndex).ElementAt(branches.Count);
                        branches.Add(Parts(sub,arm,false));
                    }
                    Guard(fork.Childs.Count()==branches.Count,"branch count");
                    items.Add(new{id=fork.Id,branches});
                }
            }
            if(!top)Guard(line.Childs.Count()==items.Count,"branch length");
            return items.ToArray();
        }
        foreach(var r in s.rungs){
            var line=write && rows.Count>=scheme.Childs.Count()?scheme.ManagementService.InsertChild(GType("PowerLine")):scheme.Childs.OrderBy(x=>x.SiblingIndex).ElementAt(rows.Count);
            if(write && order.Count>0)scheme.ManagementService.SetChildSiblingIndex(line,order.Last(),0,false);
            order.Add(line);
            var parts=Parts(line,r.parts,true);
            var coil=Device(line,parts.Length,r.coil,r.mode,true);
            Guard(line.Childs.Count()==parts.Length+1,"rung length");
            rows.Add(new{id=line.Id,index=line.SiblingIndex,parts,coil});
        }
        Guard(scheme.Childs.Count()==rows.Count,"rung count");
        Guard(scheme.Childs.OrderBy(x=>x.SiblingIndex).SequenceEqual(order),"rung order "+string.Join(",",order.Select(x=>x.Id+"="+x.SiblingIndex)));
        return new{rungs=rows};
    }
}
