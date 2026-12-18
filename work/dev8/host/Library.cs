using System;
using System.Linq;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using InSAT.Framework.Core.DataModel.Instances;
using InSAT.Framework.Core.Common;
using InSAT.Framework.Core.Services.Item.LinksManagement;
using MasterSCADA.Scheme.Common;
using MasterSCADA.Scheme.Services.ValueType;
record BrowseLibrary(long parent,string query,int offset,int limit);
record LogicQuery(long[] units,LogicOp[] changes,BrowseLibrary browse=null,EnumCopy enumeration=null);
record LogicOp(string op,long target,long? source,string name,string body,int? token,string expected);
record EnumCopy(long source,string name,string[] labels,bool update_existing=false);
partial class Probe{
    static string VisibleST(string raw,out string comments){
        comments=null;
        if(raw==null || raw.Length>8192)return null;
        var hidden=new List<string>();
        string code=Regex.Replace(raw,@"//[^\n]*|\(\*[\s\S]*?\*\)|/\*[\s\S]*?\*/",m=>{
            hidden.Add(m.Value);
            return Regex.Replace(m.Value,@"[^\n]"," ");
        });
        if(hidden.Count>0)comments=Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(
            System.Text.Encoding.UTF8.GetBytes(System.Text.Json.JsonSerializer.Serialize(hidden))));
        if(hidden.Any(c=>Regex.IsMatch(c.Substring(2),@"\(\*|/\*")) ||
           Regex.IsMatch(code,@"[^\p{L}\p{N}_\s.,:=;()<>+*/#\-]|//|\(\*|/\*|\*/|\*\)|(?i:password|passwd|secret|token|парол)"))return null;
        return code;
    }
    static object[] Enums(ItemInstance local){
        var types=local.FindChildByRefNameSimple("UserTypes");
        if(types==null)return Array.Empty<object>();
        var rows=types.Childs.Where(t=>t.ItemType.TypeName=="MasterSCADA.Types.Enum").OrderBy(t=>t.Id).ToArray();
        Guard(rows.Length<=128,"enum catalogue too large");
        return rows.Select(t=>{
            var values=t.Childs.OrderBy(p=>Convert.ToInt32(p.GetPropertyValue("SiblingIndex"))).ThenBy(p=>p.Id).ToArray();
            Guard(values.Length<=256 && values.All(p=>p.ItemType.TypeName=="MasterSCADA.Types.EnumValue"),"unexpected enum shape");
            return (object)new{id=t.Id,name=t.DisplayName,values=values.Select(p=>new{id=p.Id,name=p.DisplayName,
                code=p.GetPropertyValue("MasterSCADA.Var.InitialValue")?.ToString()}).ToArray()};
        }).ToArray();
    }
    static long CopyEnum(ItemInstance local,EnumCopy op){
        var types=local.FindChildByRefNameSimple("UserTypes");
        var source=types.Childs.Single(t=>t.Id==op.source && t.ItemType.TypeName=="MasterSCADA.Types.Enum");
        if(op.update_existing){
            Guard(source.DisplayName==op.name && op.labels.Length==source.Childs.Count() && op.labels.Length is >=1 and <=128,"enum identity");
            int position=0;
            foreach(var p in source.Childs.OrderBy(p=>Convert.ToInt32(p.GetPropertyValue("SiblingIndex"))).ThenBy(p=>p.Id)){
                Guard(p.ItemType.TypeName=="MasterSCADA.Types.EnumValue","enum item");
                var label=op.labels[position++];
                if(label!=p.DisplayName)p.DisplayName=label;
            }
            return source.Id;
        }
        Guard(!types.Childs.Any(t=>String.Equals(t.DisplayName,op.name,StringComparison.OrdinalIgnoreCase)) &&
            op.labels.Length==source.Childs.Count() && op.labels.Length is >=1 and <=128,"enum conflict");
        var dest=types.ManagementService.InsertAutoChild(source.ItemType);
        dest.DisplayName=op.name;
        int i=0;
        var seed=dest.Childs.SingleOrDefault();
        foreach(var p in source.Childs.OrderBy(p=>Convert.ToInt32(p.GetPropertyValue("SiblingIndex"))).ThenBy(p=>p.Id)){
            var child=i==0 && seed!=null?seed:dest.ManagementService.InsertAutoChild(p.ItemType);
            child.DisplayName=op.labels[i++];
            child.SetProperty("MasterSCADA.Var.InitialValue",p.GetPropertyValue("MasterSCADA.Var.InitialValue"));
        }
        return dest.Id;
    }
    static bool ProgramItem(ItemInstance x)=>x?.ItemType.TypeName is Prefix+"ProgramST" or Prefix+"ProgramFBD" or Prefix+"ProgramLD";
    static object InspectLogic(ItemInstance root, LogicQuery req){
        var libs=root.FindChildByRefNameSimple("LibraryRoot");
        if(req.browse!=null){
            var q=req.browse;
            Guard(req.changes==null && q.offset>=0 && q.limit is >=1 and <=100 && q.query.Length<=80,"browse bounds");
            var parent=root.ProjectInstance.ItemById(q.parent,RequestMode.WaitRequest);
            Guard(parent!=null,"library node missing");
            var path=new List<string>();
            var cur=parent;
            while(cur!=null && cur.Id!=libs.Id && path.Count<=32){
                path.Add(cur.DisplayName);
                cur=cur.Parent;
            }
            Guard(path.Count>0 && cur!=null && cur.Id==libs.Id,"select a library node");
            path.Reverse();
            var rows=parent.Childs.Where(x=>(x.DisplayName??"").Contains(q.query,StringComparison.OrdinalIgnoreCase))
                .OrderBy(x=>x.Id).ToArray();
            return new{q.parent,path,total=rows.Length,q.offset,entries=rows.Skip(q.offset).Take(q.limit).Select(x=>
                new{id=x.Id,name=x.DisplayName,kind=x.ItemType.TypeName,children=x.Childs.Count()}).ToArray()};
        }
        var local=libs.FindChildByRefNameSimple("ProjectLibrary");
        if(req.enumeration!=null){
            Guard(req.changes==null && req.units.Length==0,"enum only");
            using var etx=root.ProjectInstance.ActionManager.CreateTransaction("Offline derived enum");
            var id=CopyEnum(local,req.enumeration);
            etx.Commit();
            return new{id};
        }
        var group=local.FindChildByRefNameSimple("FunctionBlocks");
        var custom=group.Childs.Where(x=>x.ItemType.TypeName==Prefix+"FunctionBlockST").ToDictionary(x=>x.Id);
        var obj=root.FindChildByRefNameSimple("ObjectRoot");
        ItemInstance Ref(ItemInstance x)=>x.FollowLink(CommonLinks.Reference,LinkDirection.Forward).SingleOrDefault();
        bool Own(ItemInstance x){
            if(custom.ContainsKey(x.Id))return Ref(x)==null;
            for(var a=x;a!=null;a=a.Parent){
                if(a.Id==obj.Id)return true;
                if(Ref(a)!=null || a.ItemType.TypeName.Contains("InInstance"))return false;
            }
            return false;
        }
        var units=new Dictionary<long,ItemInstance>();
        var ports=new Dictionary<long,ItemInstance>();
        var decls=new Dictionary<long,ItemInstance>();
        Guard(req.units!=null && req.units.Length<=32,"selection size");
        foreach(long id in req.units){
            var x=root.ProjectInstance.ItemById(id,RequestMode.WaitRequest);
            Guard(x!=null && (ProgramItem(x)||custom.ContainsKey(x.Id)),"select project ST FB or program");
            units.Add(id,x);
        }
        object Unit(ItemInstance x){
            bool fb=custom.ContainsKey(x.Id);
            string body=null,comments=null;
            if(fb||x.ItemType.TypeName==Prefix+"ProgramST"){
                var s=x.FindChildByRefNameSimple("Scheme")?.GetPropertyValue("Designer.Font.Text")?.ToString()?.Replace("\r","");
                body=VisibleST(s,out comments);
            }
            var pins=x.FindChildByRefNameSimple("Parameters").Childs.Where(p=>p.ItemType.TypeName==Prefix+"Param" &&
                p.RefName is not ("En" or "EnO")).OrderBy(p=>p.Id).Select(p=>{
                ports.Add(p.Id,p);
                var v=p.GetService<ValueTypeService>();
                string val=p.GetPropertyValue("MasterSCADA.Var.InitialValue")?.ToString();
                if(val!=null && !Regex.IsMatch(val,@"\A(?:-?[0-9]{1,15}([.,][0-9]{1,9})?|True|False)\z"))val=null;
                var providers=Providers(p).Select(a=>new{id=a.Id,unit=ProgramItem(a.Parent?.Parent)?a.Parent.Parent.Id:(long?)null,
                    type=a.GetService<ValueTypeService>()?.ValueTypeString}).OrderBy(a=>a.id).ToArray();
                return new{id=p.Id,name=p.DisplayName,key=p.RefName,type=v?.ValueTypeString,access=p.GetPropertyValue("MasterSCADA.Var.AccessType")?.ToString(),initial=val,providers};
            }).ToArray();
            var definitions=x.FindChildByRefNameSimple("Declarations")?.Childs.Where(d=>d.ItemType.TypeName==Prefix+"POUTypeDeclaration")
                .OrderBy(d=>d.Id).Select(d=>{
                    decls.Add(d.Id,d);
                    var r=Ref(d);
                    return new{id=d.Id,name=d.DisplayName,template=r?.Id,type=r?.DisplayName,custom=r!=null && custom.ContainsKey(r.Id)};
                }).ToArray();
            return new{id=x.Id,name=x.DisplayName,kind=x.ItemType.TypeName.Substring(Prefix.Length),group_id=x.Parent.Id,editable=Own(x),
                body,comments,pins,instances=definitions,locals=x.FindChildByRefNameSimple("Declarations")?.Childs.Where(d=>d.ItemType.TypeName==Prefix+"LocalVar").OrderBy(d=>d.Id).Select(d=>new{id=d.Id,name=d.DisplayName,type=d.GetPropertyValue("MasterSCADA.Var.Type")?.ToString()}).ToArray()};
        }
        var snapshot=req.units.Select(id=>Unit(units[id])).ToArray();
        var libraries=libs.Childs.OrderBy(x=>x.Id).Select(x=>new{id=x.Id,name=x.DisplayName,kind=x.ItemType.TypeName,
            project=x.Id==local.Id,groups=x.Childs.Count()}).ToArray();
        var blocks=custom.Values.OrderBy(x=>x.Id).Select(x=>{
            var refs=x.FollowLink(CommonLinks.Reference,LinkDirection.Backward).Where(d=>d.ItemType.TypeName==Prefix+"POUTypeDeclaration")
                .OrderBy(d=>d.Id).ToArray();
            return new{id=x.Id,name=x.DisplayName,uses=refs.Length,instances=refs.Take(128).Select(d=>new{id=d.Id,unit=d.Parent.Parent.Id}).ToArray()};
        }).ToArray();
        var created=new List<long>();
        if(req.changes?.Length>0){
            Guard(req.changes.Length<=24,"operation count");
            using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Offline library and program links");
            foreach(var op in req.changes){
                if(op.op=="edit_token"){
                    var x=units[op.target];
                    Guard(custom.ContainsKey(x.Id) && Own(x),"local FB only");
                    var scheme=x.FindChildByRefNameSimple("Scheme");
                    string raw=scheme.GetPropertyValue("Designer.Font.Text").ToString().Replace("\r","");
                    string text=VisibleST(raw,out var comments);
                    int pos=op.token.Value;
                    Guard(text!=null && pos>=0 && pos+op.expected.Length<=text.Length &&
                          text.Substring(pos,op.expected.Length)==op.expected &&
                          Regex.IsMatch(op.body,@"\A(?:[0-9]{1,10}|T#[0-9]{1,7}(?:ms|s)|AND|XOR|OR|TRUE|FALSE|<=|>=|<>|=|<|>)\z"),"wrong edit span");
                    scheme.SetProperty("Designer.Font.Text",raw.Remove(pos,op.expected.Length).Insert(pos,op.body));
                }else if(op.op=="nest_block"){
                    var x=units[op.target];var t=units[op.source.Value];
                    Guard(custom.ContainsKey(x.Id) && custom.ContainsKey(t.Id) && Own(x) && Own(t) && x.Id!=t.Id,"local nesting only");
                    var box=x.FindChildByRefNameSimple("Declarations");
                    Guard(!box.Childs.Any(),"expected empty declarations");
                    var d=box.ManagementService.InsertInheritedCopy(t,GType("POUTypeDeclaration"),CommonLinks.Reference,null,null,null);
                    d.DisplayName=op.name;
                    d.SetProperty("MasterSCADA.Var.Type",t.DisplayName);
                    CheckReference(d,t);
                    x.FindChildByRefNameSimple("Scheme").SetProperty("Designer.Font.Text",op.body);
                }else if(op.op is "edit_body" or "copy_block"){
                    var x=units[op.target];
                    Guard(custom.ContainsKey(x.Id) && Own(x) && op.body!=null && op.body.Length<=8192,"local ST block required");
                    if(op.op=="copy_block"){
                        Guard(!group.Childs.Any(b=>String.Equals(op.name,b.DisplayName,StringComparison.OrdinalIgnoreCase)),"name conflict");
                        var copy=local.ManagementService.InsertAutoChild(GType("FunctionBlockST"));
                        copy.DisplayName=op.name;
                        var box=copy.FindChildByRefNameSimple("Parameters");
                        foreach(var p in ports.Values.Where(p=>p.Parent.Parent.Id==x.Id).OrderBy(p=>p.Id)){
                            var q=box.ManagementService.InsertAutoChild(GType("Param"));
                            q.DisplayName=p.DisplayName;
                            q.SetProperty("MasterSCADA.Var.AccessType",Convert.ToInt32(p.GetPropertyValue("MasterSCADA.Var.AccessType")));
                            var old=p.GetService<ValueTypeService>();var v=q.GetService<ValueTypeService>();
                            v.ValueTypeString=old.ValueTypeString;v.ValueString=old.ValueString;
                        }
                        created.Add(copy.Id);x=copy;
                    }
                    x.FindChildByRefNameSimple("Scheme").SetProperty("Designer.Font.Text",op.body);
                }else if(op.op=="use_block"){
                    var d=decls[op.target];var type=units[op.source.Value];
                    Guard((d.Parent.Parent.ItemType.TypeName==Prefix+"ProgramST" || custom.ContainsKey(d.Parent.Parent.Id)) && Own(d.Parent.Parent) && custom.ContainsKey(type.Id)
                        && custom.ContainsKey(Ref(d).Id),"local declaration required");
                    d.GetService<LinksManagementService>().SetLink(CommonLinks.Reference,type,LinkDirection.Forward);
                    d.SetProperty("MasterSCADA.Var.Type",type.DisplayName);
                    CheckReference(d,type);
                }else{
                    Guard(op.op is "connect" or "disconnect","operation");
                    var dst=ports[op.target];
                    Guard(ProgramItem(dst.Parent.Parent) && Own(dst.Parent.Parent) && dst.GetPropertyValue("MasterSCADA.Var.AccessType").ToString()=="Input","program input");
                    var current=Providers(dst).SingleOrDefault();
                    var svc=dst.GetService<LinksManagementService>();
                    if(current!=null){
                        Guard(ports.ContainsKey(current.Id) && ProgramItem(current.Parent.Parent) && Own(current.Parent.Parent),"outside selection");
                        svc.DeleteLink(SchemeLinks.ReadValue,current,LinkDirection.Forward);
                    }
                    if(op.op=="connect"){
                        var src=ports[op.source.Value];
                        Guard(ProgramItem(src.Parent.Parent) && Own(src.Parent.Parent) && src.Parent.Parent.Id!=dst.Parent.Parent.Id &&
                              src.GetPropertyValue("MasterSCADA.Var.AccessType").ToString()=="Output" &&
                              src.GetService<ValueTypeService>().ValueTypeString==dst.GetService<ValueTypeService>().ValueTypeString,"program output");
                        svc.SetLink(SchemeLinks.ReadValue,src,LinkDirection.Forward);
                        Guard(Providers(dst).Single().Id==src.Id,"read link failed");
                    }else Guard(current!=null && !Providers(dst).Any(),"no existing link");
                }
            }
            tx.Commit();
        }
        return new{libraries,blocks,units=snapshot,created,enums=Enums(local)};
    }
}
