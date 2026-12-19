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
record AssetPatch(long instance,long parameter,string expected,string value);
record ExtendType(long id,Tag[] fields,int? length);
record AssetBatch(ShapeSpec[] shapes,string name,Tag[] parameters,string owner,string[] instances,AssetPatch[] changes,Tag[][] presets,ExtendType[] extensions,Step[] panel,long? existing_owner_id=null);
record TemplateValue(long parameter,string expected,string value);
record InstanceFeed(long source,long target);
record AssetReq(long template,AssetBatch batch,long[] seeds,int depth,Step[] panel=null,TemplateValue[] defaults=null,long? panel_owner_id=null,ArchiveChoice[] archives=null,InstanceFeed[] feeds=null,bool verify_links=false);
record Axis(int start,int length);
record ShapeSpec(string name,string kind,Tag[] fields,string element,Axis[] axes);
partial class Probe {
    const string DStart="MasterSCADA.Dimension.Start",DLength="MasterSCADA.Dimension.Length",
        StructKind="MasterSCADA.Types.Struct",ArrayKind="MasterSCADA.Types.Array",StructField="MasterSCADA.Struct.Field",AxisKind="MasterSCADA.Types.Dimension";
    static ItemInstance Put(ItemInstance parent,string kind,string name){
        var a=parent.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(kind));
        Guard(a!=null && a.ItemType.TypeName==kind,"editor refused item");
        a.DisplayName=name;
        return a;
    }
    static ItemInstance[] OrderedChildren(ItemInstance t)=>t.Childs.OrderBy(x=>Convert.ToInt32(x.GetPropertyValue("SiblingIndex"))).ThenBy(x=>x.Id).ToArray();
    static ItemInstance[] Shapes(ItemInstance lib)=>lib.FindChildByRefNameSimple("UserTypes")?.Childs
        .Where(t=>t.ItemType.TypeName is StructKind or ArrayKind).OrderBy(t=>t.Id).ToArray()??Array.Empty<ItemInstance>();
    static string MemberType(ItemInstance p,bool array=false){
        var v=p.GetService<ValueTypeService>();
        var link=array?v.ComplexSubType:v.ComplexType;
        if(link!=null && link.Parent?.Id==(array?p.Parent:p.Parent?.Parent)?.Id)return link.DisplayName;
        return v.ValueTypeString;
    }
    static object ShapeInfo(ItemInstance t){
        bool st=t.ItemType.TypeName==StructKind;
        var members=OrderedChildren(t);
        Guard(members.Length<=128 && members.All(p=>p.ItemType.TypeName==(st?StructField:AxisKind)),"unsupported user type");
        return new{id=t.Id,name=t.DisplayName,kind=st?"STRUCT":"ARRAY",
            fields=st?members.Select(p=>new{id=p.Id,name=p.DisplayName,type=MemberType(p)}).ToArray():null,
            axes=st?null:members.Select(p=>new{id=p.Id,start=Convert.ToInt32(p.GetPropertyValue(DStart)),length=Convert.ToInt32(p.GetPropertyValue(DLength))}).ToArray(),
            element=st?null:MemberType(t,true)};
    }
    static ItemInstance Shape(ItemInstance lib,ShapeSpec spec,bool verify){
        var types=lib.FindChildByRefNameSimple("UserTypes");
        string kind=spec.kind=="STRUCT"?StructKind:ArrayKind;
        Guard(spec.kind is "STRUCT" or "ARRAY","shape kind");
        var t=types?.Childs.SingleOrDefault(x=>string.Equals(x.DisplayName,spec.name,StringComparison.OrdinalIgnoreCase));
        if(!verify){
            Guard(t==null,"existing user type");
            t=Put(types??lib,kind,spec.name);
            if(kind==StructKind){
                Guard(spec.fields.Length is >=1 and <=24,"field count");
                foreach(var p in spec.fields){
                    var f=Put(t,StructField,p.name);
                    f.GetService<ValueTypeService>().ValueTypeString=p.type;
                }
            }else{
                Guard(spec.axes.Length is >=1 and <=3,"rank");
                t.GetService<ValueTypeService>().ValueTypeString=spec.element;
                var seed=t.Childs.Single();
                int i=0;
                foreach(var axis in spec.axes){
                    var a=i++==0?seed:t.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(AxisKind));
                    Guard(axis.length is >=1 and <=64,"array size");
                    a.SetProperty(DStart,axis.start);a.SetProperty(DLength,axis.length);
                }
            }
        }
        Guard(t!=null && t.ItemType.TypeName==kind && t.DisplayName==spec.name,"type identity");
        var children=OrderedChildren(t);
        if(kind==StructKind){
            Guard(children.Length==spec.fields.Length,"field count");
            for(int i=0;i<children.Length;i++)Guard(children[i].DisplayName==spec.fields[i].name &&
                MemberType(children[i])==spec.fields[i].type,"field readback");
        }else{
            Guard(children.Length==spec.axes.Length && MemberType(t,true)==spec.element,"array identity");
            for(int i=0;i<children.Length;i++)Guard(Convert.ToInt32(children[i].GetPropertyValue(DStart))==spec.axes[i].start &&
                Convert.ToInt32(children[i].GetPropertyValue(DLength))==spec.axes[i].length,"axis readback");
        }
        return t;
    }
    static (object,bool) FixtureShapes(ItemInstance root,Step step,bool verify){
        var lib=root.ProjectInstance.RootItem.FindChildByRefNameSimple("LibraryRoot").FindChildByRefNameSimple("ProjectLibrary");
        using var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("Offline fixture types");
        var types=step.shapes.Select(s=>ShapeInfo(Shape(lib,s,verify))).ToArray();
        if(!verify)tx.Commit();
        return (new{created=!verify,types},!verify);
    }
    static (object,bool) FixtureInstances(ItemInstance root,Step step,bool verify){
        var lib=root.ProjectInstance.RootItem.FindChildByRefNameSimple("LibraryRoot").FindChildByRefNameSimple("ProjectLibrary");
        var owner=Find(root,"DataBench",Obj);
        var folder=lib.FindChildByRefNameSimple("ObjectRoot");
        var first=step.parameters.Single();
        Guard(owner!=null && first.name=="Setting" && ScalarAsset(first.type) && step.samples.Length is >=1 and <=16,"fixture");
        using var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("Offline instance replay");
        var type=verify?Find(folder,"SampleUnit",Obj):Put(folder??lib,Obj,"SampleUnit");
        var p=verify?Find(type,"Setting",Attr):Put(type,Attr,"Setting");
        if(!verify){
            var v=p.GetService<ValueTypeService>();
            v.ValueTypeString=first.type;v.ValueString=first.value;
        }
        Check(p,first);
        if(step.flags!=null){
            Guard(step.flags.Length==step.samples.Length,"status count");
            var flag=verify?Find(type,"Enabled",Attr):Put(type,Attr,"Enabled");
            if(!verify){
                var v=flag.GetService<ValueTypeService>();v.ValueTypeString="BOOL";v.ValueString="False";
            }
            Check(flag,new Tag("Enabled","BOOL","False"));
        }
        int idx=0;
        foreach(var s in step.samples){
            Guard(s.type==first.type,"sample type");
            var inst=verify?Find(owner,s.name,InstanceType):owner.ManagementService.InsertInheritedCopy(type,
                TypesManager.Instance.GetItemType(InstanceType),CommonLinks.Reference,null,null,null);
            if(!verify)inst.DisplayName=s.name;
            CheckReference(inst,type);
            var attr=Find(inst,"Setting",Attr);
            if(!verify && s.value!=first.value)attr.GetService<ValueTypeService>().ValueString=s.value;
            Check(attr,new Tag("Setting",s.type,s.value));
            if(step.flags!=null){
                var status=step.flags[idx++];
                Guard(status.type=="BOOL" && status.name==s.name,"status mismatch");
                var flag=Find(inst,"Enabled",Attr);
                if(!verify)flag.GetService<ValueTypeService>().ValueString=status.value;
                Check(flag,new Tag("Enabled","BOOL",status.value));
            }
        }
        if(!verify)tx.Commit();
        return (new{created=!verify,instances=step.samples.Length},!verify);
    }
    static ItemInstance[] Templates(ItemInstance lib){
        var folder=lib.FindChildByRefNameSimple("ObjectRoot");
        var result=new List<ItemInstance>();
        void Walk(ItemInstance parent,int depth){
            Guard(depth<=16 && result.Count<=1000,"template index bounds");
            foreach(var x in parent.Childs){
                if(x.ItemType.TypeName==Obj)result.Add(x);
                if(x.ItemType.TypeName==Group)Walk(x,depth+1);
            }
        }
        if(folder!=null)Walk(folder,0);
        Guard(result.Count<=1000,"large library");
        return result.OrderBy(p=>p.Id).ToArray();
    }
    static ItemInstance[] DirectInstances(ItemInstance template)=>template.FollowLink(CommonLinks.Reference,LinkDirection.Backward)
        .Where(x=>x.ItemType.TypeName==InstanceType).OrderBy(p=>p.Id).ToArray();
    static bool LocalOwner(ItemInstance x,ItemInstance tree){
        for(var p=x;p!=null;p=p.Parent){
            if(p.Id==tree.Id)return true;
            if(p.ItemType.TypeName is not (Obj or Group) || p.FollowLink(CommonLinks.Reference,LinkDirection.Forward).Any())return false;
        }
        return false;
    }
    static bool ScalarAsset(string type)=>type is "INT" or "DINT" or "BOOL" or "REAL";
    static object WriteDefaults(ItemInstance root,AssetReq req){
        var lib=root.FindChildByRefNameSimple("LibraryRoot").FindChildByRefNameSimple("ProjectLibrary");
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        var template=Templates(lib).Single(t=>t.Id==req.template);
        var instances=DirectInstances(template);
        Guard(!template.FollowLink(CommonLinks.Reference,LinkDirection.Forward).Any() &&
              instances.Length<=128 && instances.All(it=>LocalOwner(it.Parent,tree)),"select local direct template instances");
        Guard(req.defaults.Length is >=1 and <=16 && req.defaults.Select(x=>x.parameter).Distinct().Count()==req.defaults.Length,
              "select distinct defaults");
        var commands=new List<Action>();
        foreach(var edit in req.defaults){
            var attr=template.Childs.Single(a=>a.Id==edit.parameter && a.ItemType.TypeName==Attr);
            var svc=attr.GetService<ValueTypeService>();
            Guard(!Providers(attr).Any() && ScalarAsset(svc.ValueTypeString) && svc.ComplexType==null &&
                  svc.ValueString==edit.expected,"invalid or linked template setting");
            foreach(var inst in instances){
                var p=inst.Childs.Single(x=>x.ItemType.TypeName==Attr && x.DisplayName==attr.DisplayName);
                Guard(!Providers(p).Any() && p.GetService<ValueTypeService>().ValueTypeString==svc.ValueTypeString,
                      "instance input or type mismatch");
            }
            commands.Add(()=>{
                svc.ValueString=edit.value;
                Guard(Canonical(svc.ValueTypeString,svc.ValueString)==Canonical(svc.ValueTypeString,edit.value),"template default mismatch");
            });
        }
        using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Local object template defaults");
        foreach(var apply in commands)apply();
        tx.Commit();
        return new {changed=commands.Count};
    }
    static object InstanceFeeds(ItemInstance root,AssetReq req,out bool changed){
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        var template=Templates(Library(root,"ProjectLibrary")).Single(t=>t.Id==req.template);
        var instances=DirectInstances(template);
        Guard(instances.Length is >=1 and <=128 && !template.FollowLink(CommonLinks.Reference,LinkDirection.Forward).Any(),
              "local template required");
        Guard(req.feeds.Length is >=1 and <=32 && req.feeds.Select(x=>x.target).Distinct().Count()==req.feeds.Length,
              "select unique local targets");
        var rows=new List<object>();
        changed=false;
        foreach(var feed in req.feeds){
            var src=root.ProjectInstance.ItemById(feed.source,RequestMode.WaitRequest);
            var dst=root.ProjectInstance.ItemById(feed.target,RequestMode.WaitRequest);
            Guard(src!=null && src.ItemType.TypeName==Attr && src.Parent.ItemType.TypeName==Obj && LocalOwner(src.Parent,tree)
                  && dst!=null && dst.ItemType.TypeName==Attr && instances.Any(x=>x.Id==dst.Parent.Id)
                  && LocalOwner(dst.Parent.Parent,tree),"expected object to local instance");
            var field=template.Childs.Single(x=>x.ItemType.TypeName==Attr && x.DisplayName==dst.DisplayName);
            var type=field.GetService<ValueTypeService>().ValueTypeString;
            Guard(!Providers(field).Any() && ScalarAsset(type) && dst.GetService<ValueTypeService>().ValueTypeString==type,
                  "template has a source or type mismatch");
            var (_,added)=ConnectParameters(root,src,dst,null,null,req.verify_links);
            changed|=added;
            rows.Add(new{source=src.Id,target=dst.Id,instance=dst.Parent.Id,field=field.Id,type,added});
        }
        return new{rows,changed};
    }
    static object AssetSnapshot(ItemInstance root,long id){
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        var lib=root.FindChildByRefNameSimple("LibraryRoot").FindChildByRefNameSimple("ProjectLibrary");
        var templates=Templates(lib);
        var selected=templates.SingleOrDefault(t=>t.Id==id);
        Guard(id==0 || selected!=null,"select a project template");
        var groups=lib.FindChildByRefNameSimple("UserTypes");
        var types=Shapes(lib);
        var catalog=templates.Select(t=>new{id=t.Id,name=t.DisplayName,parent=t.Parent.Id,folder=t.Parent.DisplayName,
            uses=DirectInstances(t).Length,fields=t.Childs.Count(p=>p.ItemType.TypeName==Attr)}).ToArray();
        object Field(ItemInstance a){
            var v=a.GetService<ValueTypeService>();
            var type=v.ValueTypeString;
            var value=ScalarAsset(type)?v.ValueString:null;
            if(value!=null && !System.Text.RegularExpressions.Regex.IsMatch(value,@"\A(?:-?\d{1,15}([.,]\d{1,10})?([eE][+-]?\d{1,3})?|True|False)\z"))value=null;
            return new{id=a.Id,name=a.DisplayName,type,value,shape=v.ComplexType?.Id,
                sources=Providers(a).Select(p=>p.Id).OrderBy(k=>k).ToArray(),
                consumers=a.FollowLink(SchemeLinks.ReadValue,LinkDirection.Backward).Select(p=>p.Id).OrderBy(k=>k).ToArray()};
        }
        object Item(ItemInstance x){
            var items=x.Childs.Where(p=>p.ItemType.TypeName==Attr).OrderBy(p=>p.Id).ToArray();
            Guard(items.Length<=128,"attribute limit");
            return new{id=x.Id,name=x.DisplayName,parent=x.Parent.Id,owner=x.Parent.DisplayName,local=LocalOwner(x.Parent,tree),parameters=items.Select(Field).ToArray()};
        }
        var instances=selected==null?Array.Empty<ItemInstance>():DirectInstances(selected);
        return new{catalog,types=types.Select(ShapeInfo).ToArray(),reserved=groups?.Childs.Select(p=>p.DisplayName).OrderBy(n=>n).ToArray()??Array.Empty<string>(),
            template=selected==null?null:Item(selected),instances=instances.Take(128).Select(Item).ToArray(),truncated=instances.Length>128};
    }
    static object WriteAssets(ItemInstance root,AssetReq req){
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        var lib=root.FindChildByRefNameSimple("LibraryRoot").FindChildByRefNameSimple("ProjectLibrary");
        var batch=req.batch;
        ItemInstance type=req.template==0?null:Templates(lib).Single(t=>t.Id==req.template);
        using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Offline types and instances");
        var types=batch.shapes.Select(s=>Shape(lib,s,false)).ToArray();
        foreach(var edit in batch.extensions??Array.Empty<ExtendType>()){
            var target=Shapes(lib).Single(t=>t.Id==edit.id);
            if(target.ItemType.TypeName==StructKind){
                Guard(edit.length==null && edit.fields.Length is >=1 and <=12,"append fields only");
                foreach(var field in edit.fields){
                    Guard(!target.Childs.Any(p=>string.Equals(p.DisplayName,field.name,StringComparison.OrdinalIgnoreCase)),"field exists");
                    Put(target,StructField,field.name).GetService<ValueTypeService>().ValueTypeString=field.type;
                }
            }else{
                var dim=OrderedChildren(target).Last();
                Guard(edit.fields.Length==0 && edit.length is >=1 and <=64 && edit.length.Value>Convert.ToInt32(dim.GetPropertyValue(DLength)),"only growth is supported");
                dim.SetProperty(DLength,edit.length.Value);
            }
        }
        if(batch.name!=null){
            Guard(type==null && !Templates(lib).Any(x=>string.Equals(x.DisplayName,batch.name,StringComparison.OrdinalIgnoreCase)),"template conflict");
            type=Put(lib.FindChildByRefNameSimple("ObjectRoot")??lib,Obj,batch.name);
            foreach(var p in batch.parameters){
                var a=Put(type,Attr,p.name);
                var v=a.GetService<ValueTypeService>();
                v.ValueTypeString=p.type;
                if(ScalarAsset(p.type))v.ValueString=p.value;
                else Guard(Shapes(lib).Any(x=>x.Id==v.ComplexType?.Id && x.DisplayName==p.type),"wrong parameter type");
            }
        }
        var created=new List<long>();
        if(batch.instances.Length>0){
            Guard(type!=null,"missing type");
            ItemInstance parent;
            if(batch.existing_owner_id is long target){
                Guard(batch.name==null && batch.shapes.Length==0 && batch.extensions.Length==0 && batch.changes.Length==0,"append only");
                parent=root.ProjectInstance.ItemById(target,RequestMode.WaitRequest);
                Guard(parent!=null && parent.ItemType.TypeName==Obj && parent.DisplayName==batch.owner &&
                      LocalOwner(parent,tree),"expected local owner ID and name");
                Guard(batch.panel==null || parent.Parent.Id==tree.Id,"panel requires a top-level owner");
                var names=new HashSet<string>(parent.Childs.Select(x=>x.DisplayName),StringComparer.OrdinalIgnoreCase);
                Guard(batch.instances.All(name=>names.Add(name)),"instance name conflict under existing owner");
            }else{
                Guard(!tree.Childs.Any(x=>String.Equals(x.DisplayName,batch.owner,StringComparison.OrdinalIgnoreCase)),"owner exists");
                parent=Put(tree,Obj,batch.owner);
            }
            foreach(var name in batch.instances){
                var inst=parent.ManagementService.InsertInheritedCopy(type,TypesManager.Instance.GetItemType(InstanceType),CommonLinks.Reference,null,null,null);
                inst.DisplayName=name;
                CheckReference(inst,type);
                if(batch.presets!=null)foreach(var tag in batch.presets[created.Count]){
                    var p=Find(inst,tag.name,Attr);
                    Guard(p!=null && !Providers(p).Any() && ScalarAsset(tag.type) &&
                        p.GetService<ValueTypeService>().ValueTypeString==tag.type,"unsafe override");
                    p.GetService<ValueTypeService>().ValueString=tag.value;
                    Check(p,tag);
                }
                created.Add(inst.Id);
            }
        }
        foreach(var patch in batch.changes){
            Guard(type!=null,"template required");
            var inst=DirectInstances(type).Single(p=>p.Id==patch.instance);
            Guard(LocalOwner(inst.Parent,tree),"not a local object instance");
            CheckReference(inst,type);
            var a=inst.Childs.Single(p=>p.ItemType.TypeName==Attr && p.Id==patch.parameter);
            var v=a.GetService<ValueTypeService>();
            Guard(ScalarAsset(v.ValueTypeString) && v.ValueString==patch.expected && !Providers(a).Any(),"linked or changed value");
            v.ValueString=patch.value;
            Guard(Canonical(v.ValueTypeString,v.ValueString)==Canonical(v.ValueTypeString,patch.value),"value readback");
        }
        tx.Commit();
        return new{template=type?.Id??0,created,types=types.Select(t=>t.Id).ToArray()};
    }
    static bool AddEquipmentPanel(ItemInstance root,AssetReq req){
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        var steps=req.panel;
        Guard(steps.Length==2 && steps[0].parent.Length==1 && steps[0].op=="screen" && steps[1].op=="bind","equipment panel");
        var owner=Resolve(tree,steps[0].parent);
        Guard(owner.Id==req.panel_owner_id && owner.ItemType.TypeName==Obj && LocalOwner(owner,tree),"expected local station");
        var windows=owner.FindChildByRefNameSimple("Resources")?.FindChildByRefNameSimple("Mnemoschemes");
        var existing=windows?.Childs.SingleOrDefault(x=>string.Equals(x.DisplayName,steps[0].name,StringComparison.OrdinalIgnoreCase));
        if(existing!=null){
            Guard(existing.ItemType.TypeName==WindowType && existing.DisplayName==steps[0].name &&
                  existing.FindChildByRefNameSimple("Elements")?.Childs.Count()==steps[0].elements.Length,"existing panel conflict");
            Panel(root,steps,true);
            return false;
        }
        Panel(root,steps,false);
        return true;
    }
    static object Panel(ItemInstance root,Step[] steps,bool verify){
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        Guard(steps.Length==2 && steps[0].op=="screen" && steps[1].op=="bind" &&
              steps[0].name==steps[1].name && steps[0].parent.SequenceEqual(steps[1].parent),"panel spec");
        var (screen,c)=Screen(tree,steps[0],verify);
        var (bindings,b)=Bind(tree,steps[1],verify);
        Guard(verify?(!c && !b):(c && b),"panel state");
        return new{screen,bindings};
    }
    static object AssetDependencies(ItemInstance root,AssetReq req){
        var tree=root.FindChildByRefNameSimple("ObjectRoot");
        var local=root.FindChildByRefNameSimple("LibraryRoot").FindChildByRefNameSimple("ProjectLibrary");
        bool Inside(ItemInstance a){
            for(var x=a;x!=null;x=x.Parent)if(x.Id==tree.Id || x.Id==local.Id)return true;
            return false;
        }
        Guard(req.depth is >=1 and <=6 && req.seeds.Length is >=1 and <=32,"dependency bounds");
        var queue=new Queue<(ItemInstance,int)>();
        var nodes=new Dictionary<long,object>();
        var edges=new HashSet<(long src,long dst,string link)>();
        bool limited=false;
        void Visit(ItemInstance p,int depth){
            if(nodes.ContainsKey(p.Id))return;
            bool localItem=Inside(p);
            nodes.Add(p.Id,new{id=p.Id,kind=p.ItemType.TypeName,name=localItem?p.DisplayName:null,depth,external=!localItem});
            if(localItem && depth<req.depth)queue.Enqueue((p,depth));
        }
        foreach(var id in req.seeds){
            var p=root.ProjectInstance.ItemById(id,RequestMode.WaitRequest);
            Guard(p!=null && Inside(p),"expected local seed");
            Visit(p,0);
        }
        var types=TypesManager.Instance.LinkTypes.Where(t=>t.TypeName is "MasterSCADA.HasType" or "MasterSCADA.HasSubType").ToArray();
        Guard(types.Length==2,"type links");
        while(queue.Count>0 && !limited){
            var (item,level)=queue.Dequeue();
            void Edge(ItemInstance other,string kind,bool forward){
                if(edges.Count>=1024 || (nodes.Count>=256 && !nodes.ContainsKey(other.Id))){limited=true;return;}
                Visit(other,level+1);
                edges.Add(forward?(item.Id,other.Id,kind):(other.Id,item.Id,kind));
            }
            foreach(var dir in new[]{LinkDirection.Backward,LinkDirection.Forward}){
                bool forward=dir==LinkDirection.Forward;
                foreach(var a in item.FollowLink(CommonLinks.Reference,dir).Take(257))Edge(a,"Reference",forward);
                foreach(var a in item.FollowLink(SchemeLinks.ReadValue,dir).Take(257))Edge(a,"ReadValue",forward);
                foreach(var a in item.FollowLink(SchemeLinks.InLink,dir).Take(257))Edge(a,"HMI.Input",!forward);
                foreach(var a in item.FollowLink(SchemeLinks.OutLink,dir).Take(257))Edge(a,"HMI.Output",!forward);
                foreach(var t in types)foreach(var a in item.FollowLink(t,dir).Take(257))Edge(a,t.TypeName,forward);
            }
            // Each owner depends on its interface. Avoid walking arbitrary UI descendants.
            bool member(ItemInstance p)=>p.ItemType.TypeName is Attr or StructField or AxisKind or Prefix+"Param" or Prefix+"POUTypeDeclaration" or Prefix+"LocalVar";
            if(member(item) && item.Parent!=null){
                var p=item.Parent;
                if(p.RefName is "Parameters" or "Declarations" && p.Parent!=null)p=p.Parent;
                Edge(p,"Member",false);
            }
            if(item.ItemType.TypeName is Obj or InstanceType or StructKind or ArrayKind or Attr)
                foreach(var p in item.Childs.Where(member).Take(257))Edge(p,"Member",true);
            if(ProgramItem(item)||item.ItemType.TypeName==Prefix+"FunctionBlockST")
                foreach(var p in item.Childs.Where(c=>c.RefName is "Parameters" or "Declarations").SelectMany(c=>c.Childs).Where(member).Take(257))Edge(p,"Member",true);
        }
        return new{limited,nodes=nodes.Values.ToArray(),edges=edges.OrderBy(e=>e.src).ThenBy(e=>e.dst).ThenBy(e=>e.link)
           .Select(e=>new{source=e.src,target=e.dst,e.link}).ToArray()};
    }
}
