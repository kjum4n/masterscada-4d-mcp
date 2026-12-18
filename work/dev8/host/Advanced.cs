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

partial class Probe {
    static void AdvancedGraph(ItemInstance pou,ItemInstance scheme,Dictionary<long,ItemInstance> pins,Alter[] ops){
        bool ld=pou.ItemType.TypeName==Prefix+"ProgramLD";
        IEnumerable<ItemInstance> Walk(ItemInstance parent){
            foreach(var x in parent.Childs){
                yield return x;
                if(x.ItemType.TypeName is Prefix+"PowerBranch" or Prefix+"PowerLine")
                    foreach(var child in Walk(x))yield return child;
            }
        }
        var items=Walk(scheme).ToDictionary(x=>x.Id);
        ItemInstance Ref(ItemInstance x)=>x.FollowLink(CommonLinks.Reference,LinkDirection.Forward).Single();
        foreach(var op in ops){
            if(op.op=="layout"){
                Guard(!ld && op.target==pou.Id && op.positions.Length==items.Count,"layout scope");
                foreach(var pt in op.positions){
                    var b=items[pt.id];
                    Guard(b.ItemType.TypeName==Prefix+"POUTypeUsage" && pt.x is >=0 and <=10000 && pt.y is >=0 and <=10000,"layout range");
                    b.SetProperty("Designer.Layout.X",(double)pt.x);
                    b.SetProperty("Designer.Layout.Y",(double)pt.y);
                }
                continue;
            }
            var item=items[op.target];
            if(op.op=="tune"){
                Guard(item.ItemType.TypeName is Prefix+"POUTypeUsage" or Prefix+"POUTypeUsage.LD","block instance");
                var decl=Ref(item);
                Guard(decl.Parent.Id==pou.FindChildByRefNameSimple("Declarations").Id &&
                      decl.ItemType.TypeName==Prefix+"POUTypeDeclaration","local declaration");
                var tpl=Ref(decl);
                var typ=tpl.ItemType.TypeName;
                Guard(typ.StartsWith(Prefix+"FB."),"standard block");
                var kind=typ.Substring((Prefix+"FB.").Length);
                var next=op.block??kind;
                bool timer=kind is "TON" or "TOF" or "TP";
                bool count=kind is "CTU" or "CTD" or "CTUD";
                bool edge=kind is "R_TRIG" or "F_TRIG";
                Guard(timer || count || edge,"unsupported FB");
                if(next!=kind){
                    Guard((timer && next is "TON" or "TOF" or "TP") || (edge && next is "R_TRIG" or "F_TRIG"),"incompatible ports");
                    Guard(items.Values.Count(u=>u.ItemType.TypeName is Prefix+"POUTypeUsage" or Prefix+"POUTypeUsage.LD" && Ref(u).Id==decl.Id)==1,"shared declaration");
                    var replacement=tpl.Parent.Childs.Single(z=>z.ItemType.TypeName==Prefix+"FB."+next);
                    decl.GetService<LinksManagementService>().SetLink(CommonLinks.Reference,replacement,LinkDirection.Forward);
                    decl.SetProperty("MasterSCADA.Var.Type",next);
                    CheckReference(decl,replacement);
                }
                if(op.pt_ms!=null || op.pv!=null){
                    Guard((timer && op.pt_ms is >=1 and <=600000 && op.pv==null) ||
                          (count && op.pv is >=1 and <=32767 && op.pt_ms==null),"preset");
                    var pin=item.FindChildByRefNameSimple("Parameters").Childs.Single(z=>z.DisplayName==(timer?"PT":"PV"));
                    Guard(!Providers(pin).Any(),"linked preset");
                    pin.GetService<ValueTypeService>().ValueString=timer?"T#"+op.pt_ms+"ms":op.pv.ToString();
                }
                continue;
            }
            Guard(ld,"requires ladder");
            void Populate(ItemInstance line, ArmPart[] parts){
                Guard(line.ItemType.TypeName==Prefix+"PowerLine" && !line.Childs.Any() && parts.Length is >=1 and <=16,"empty branch required");
                foreach(var part in parts){
                    var pin=pins[part.source];
                    Guard(part.mode is "None" or "Inverse" && pin.GetService<ValueTypeService>().ValueTypeString=="BOOL"
                          && pin.GetPropertyValue("MasterSCADA.Var.AccessType").ToString()=="Input","input contact");
                    var contact=line.ManagementService.InsertInheritedCopy(pin,GType("Contact"),CommonLinks.Reference,null,null,null);
                    contact.SetProperty(Prefix+"ContactType",Enum.Parse<ContactType>(part.mode));
                }
            }
            if(op.op=="insert_branch"){
                var line=item.Parent;
                Guard(line.ItemType.TypeName==Prefix+"PowerLine" && op.branches.Length is >=2 and <=8,"branch anchor");
                var prev=line.Childs.OrderBy(x=>x.SiblingIndex).TakeWhile(x=>x.Id!=item.Id).LastOrDefault();
                var fork=line.ManagementService.InsertChild(GType("PowerBranch"));
                line.ManagementService.SetChildSiblingIndex(fork,prev,0,false);
                for(int i=0;i<op.branches.Length;i++){
                    var arm=i<fork.Childs.Count()?fork.Childs.OrderBy(x=>x.SiblingIndex).ElementAt(i):fork.ManagementService.InsertChild(GType("PowerLine"));
                    Populate(arm,op.branches[i]);
                }
            }else if(op.op=="add_arm"){
                Guard(item.ItemType.TypeName==Prefix+"PowerBranch" && item.Childs.Count()<8 && op.branches.Length==1,"arm limit");
                var prev=item.Childs.OrderBy(x=>x.SiblingIndex).Last();
                var arm=item.ManagementService.InsertChild(GType("PowerLine"));
                item.ManagementService.SetChildSiblingIndex(arm,prev,0,false);
                Populate(arm,op.branches[0]);
            }else{
                Guard((op.op=="remove_arm" && item.ItemType.TypeName==Prefix+"PowerLine" &&
                       item.Parent.ItemType.TypeName==Prefix+"PowerBranch" && item.Parent.Childs.Count()>2) ||
                      (op.op=="remove_branch" && item.ItemType.TypeName==Prefix+"PowerBranch" &&
                       item.Parent.Childs.Any(x=>x.Id!=item.Id && x.ItemType.TypeName is Prefix+"Contact" or Prefix+"PowerBranch")),"unsafe branch removal");
                item.ManagementService.Delete(false);
            }
        }
    }
}
