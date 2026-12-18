using System;
using System.Collections.Generic;
using System.Linq;
using InSAT.Framework.Core.DataModel.Instances;
using InSAT.Framework.Core.DataModel.Types;
using InSAT.Framework.Core.Common;
using InSAT.Framework.Core.Services.Item.LinksManagement;
using MasterSCADA.Scheme.Common;
using MasterSCADA.Scheme.Services.ValueType;

record StPin(string name,string type,string direction,string initial);
record StBlock(string name,string type);
record StFeed(string input,string program,string output,string instance=null);
record StUnit(string name,StPin[] variables,StBlock[] blocks,string body,StUnit[] definitions,StFeed[] feeds=null);

partial class Probe
{
    const string Prefix="MasterSCADA.Program.";
    static (object,bool) Structured(ItemInstance root, Step step, bool verify)
    {
        var owner=Resolve(root,step.parent);
        if(owner.ItemType.TypeName!=Obj || step.parent.Length!=1)
            throw new Exception("Expected a dedicated demo object");
        var libraries=root.ProjectInstance.RootItem.FindChildByRefNameSimple("LibraryRoot");
        var local=libraries.FindChildByRefNameSimple("ProjectLibrary");
        var catalog=libraries.FindChildByRefNameSimple("MainLibrary").Childs.Single(x=>x.Id==3049);
        var templates=catalog.Childs.SelectMany(g=>g.Childs)
            .Where(x=>new[]{"TON","TOF","TP","R_TRIG","F_TRIG","SR","RS","CTU","CTD"}.Contains(x.DisplayName)
                    && x.ItemType.TypeName==Prefix+"FB."+x.DisplayName)
            .ToDictionary(x=>x.DisplayName);
        if(templates.Count!=9)throw new Exception("Unsupported standard library");
        var rows=new List<object>();
        bool changed=false;
        using var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("MCP typed ST");
        foreach(var unit in step.unit.definitions.Append(step.unit)){
            bool program=ReferenceEquals(unit,step.unit);
            var kind=Prefix+(program?"ProgramST":"FunctionBlockST");
            var group=program?owner.FindChildByRefNameSimple("Resources").Childs.FirstOrDefault(x=>x.ItemType.TypeName==Prefix+"Programs")
                    :local.FindChildByRefNameSimple("FunctionBlocks");
            var pou=group==null?null:Find(group,unit.name,kind);
            bool create=pou==null;
            if(create){
                if(verify)throw new Exception("Missing program or FB: "+unit.name);
                pou=(program?owner:local).ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(kind))
                    ??throw new Exception("Cannot insert "+kind);
                pou.DisplayName=unit.name;
                changed=true;
            }
            var box=pou.FindChildByRefNameSimple("Parameters");
            var decl=pou.FindChildByRefNameSimple("Declarations");
            var vars=new List<object>();
            var instances=new List<object>();
            foreach(var v in unit.variables){
                bool input=v.direction=="input";
                bool wired=program && v.direction!="local";
                var feed=program && input?unit.feeds?.SingleOrDefault(f=>f.input==v.name):null;
                ItemInstance attr=null;
                if(feed?.instance!=null){
                    var sample=Find(owner,feed.instance,InstanceType);
                    Guard(sample!=null && owner.DisplayName=="DataBench" && (feed.output=="Setting" || feed.output=="Enabled"),"fixture source");
                    attr=Find(sample,feed.output,Attr);
                    Guard(attr!=null && attr.GetService<ValueTypeService>().ValueTypeString==v.type,"fixture type");
                }else if(feed!=null){
                    var other=Find(group,feed.program,Prefix+"ProgramST");
                    Guard(other!=null && other.Id!=pou.Id,"missing source program");
                    attr=Find(other.FindChildByRefNameSimple("Parameters"),feed.output,Prefix+"Param");
                    Guard(attr!=null && attr.GetPropertyValue("MasterSCADA.Var.AccessType").ToString()=="Output" &&
                        attr.GetService<ValueTypeService>().ValueTypeString==v.type,"source pin type");
                }else if(wired)attr=Find(owner,v.name,Attr)??throw new Exception("Missing parameter "+v.name);
                var pin=Find(box,v.name,Prefix+"Param");
                if(create && pin==null){
                    pin=box.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(Prefix+"Param"))
                         ??throw new Exception("Parameter refused "+v.name);
                    pin.DisplayName=v.name;
                    pin.SetProperty("MasterSCADA.Var.AccessType",input?0:1);
                    var val=pin.GetService<ValueTypeService>();
                    val.ValueTypeString=v.type;
                    if(v.initial!=null)val.ValueString=v.initial;
                    if(wired)(input?pin:attr).GetService<LinksManagementService>().SetLink(SchemeLinks.ReadValue,input?attr:pin,LinkDirection.Forward);
                }
                if(pin==null || pin.DisplayName!=v.name ||
                   Convert.ToInt32(pin.GetPropertyValue("MasterSCADA.Var.AccessType"))!=(input?0:1))
                    throw new Exception("Wrong ST parameter "+v.name);
                if(v.initial==null){
                    var target=pin.GetService<ValueTypeService>().ComplexType;
                    Guard(!wired && target!=null && target.DisplayName==v.type && Shapes(local).Any(t=>t.Id==target.Id),"local aggregate pin");
                }else Check(pin,new Tag(v.name,v.type,v.initial));
                if(wired && Providers(input?pin:attr).SingleOrDefault()?.Id!=(input?attr:pin).Id)
                    throw new Exception("Missing signal link "+v.name);
                vars.Add(new{v.name,v.type,v.direction,v.initial,pin_id=pin.Id,attribute_id=attr?.Id});
            }
            foreach(var inst in unit.blocks){
                if(!templates.TryGetValue(inst.type,out var template))throw new Exception("Unknown FB "+inst.type);
                var declaration=Find(decl,inst.name,Prefix+"POUTypeDeclaration");
                if(create && declaration==null){
                    declaration=decl.ManagementService.InsertInheritedCopy(template,TypesManager.Instance.GetItemType(Prefix+"POUTypeDeclaration"),
                               CommonLinks.Reference,null,null,null)??throw new Exception("FB declaration refused");
                    declaration.DisplayName=inst.name;
                    declaration.SetProperty("MasterSCADA.Var.Type",inst.type);
                }
                if(declaration==null || declaration.DisplayName!=inst.name)throw new Exception("Missing FB "+inst.name);
                CheckReference(declaration,template);
                instances.Add(new{inst.name,inst.type,id=declaration.Id,template_id=template.Id});
            }
            if(decl.Childs.Count(x=>x.ItemType.TypeName==Prefix+"POUTypeDeclaration")!=unit.blocks.Length)
                throw new Exception("Additional declarations");
            var body=pou.FindChildByRefNameSimple("Scheme");
            if(create)body.SetProperty("Designer.Font.Text",unit.body);
            string read=body.GetPropertyValue("Designer.Font.Text")?.ToString()?.Replace("\r","");
            if(read!=unit.body.Replace("\r","") || pou.DisplayName!=unit.name)
                throw new Exception("ST readback mismatch: "+unit.name);
            rows.Add(new{unit.name,id=pou.Id,kind,body=read,variables=vars,blocks=instances});
            if(!program)templates.Add(unit.name,pou);
        }
        if(changed)tx.Commit();
        return(new{kind="structured",units=rows,created=changed},changed);
    }
}
