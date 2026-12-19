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
record NativeReq(string job,long id,long target,string value,string expected,long[] programs=null,Alter[] operations=null,LogicQuery logic=null,AssetReq assets=null,PeriodRequest period=null,MatrixRequest matrix=null,ExistingRequest existing=null,ExistingRequest[] bundle=null,bool tolerate=false,DesignRequest design=null,PenChange pen_change=null,ArchiveChoice[] signal_archives=null,AlarmInput alarms=null,DisplayBatch displays=null,ReportWires report_wires=null,AnalogChoice[] analog=null,FlowEdit flow_edit=null);
partial class Probe {
    static object Native(string bin,string lab){
        var r=JsonSerializer.Deserialize<NativeReq>(Console.In.ReadToEnd());
        var folder=Path.Combine(lab,"native",Guid.ParseExact(r.job,"N").ToString("N"));
        var name=Path.GetFileName(Directory.GetDirectories(folder).Single());
        CoreInitializer.InitializeIfNeed(bin,Path.Combine(lab,"user"));
        SystemServices.Instance.AddService(typeof(IUIServiceBase),DispatchProxy.Create<IUIServiceBase,Progress>(),true);
        var info=new ProjectInfo(name,folder){StoreTypeName="FirebirdStore"};
        using var store=info.CreateStoreInstance();
        var service=store.StoreService;
        using var project=service.OpenProject();
        Guard(project.Name==name && !service.OpenedAsReadOnly,"project state");
        if(r.analog!=null){
            var result=AnalogSettings(project.RootItem,r.analog,out var dirtyAnalog);
            if(dirtyAnalog)service.SaveProject();
            return result;
        }
        if(r.flow_edit!=null){
            var result=ChangeReportFlow(project.RootItem,r.flow_edit,out var dirtyFlow);
            if(dirtyFlow)service.SaveProject();
            return result;
        }
        if(r.report_wires!=null){
            var result=RewireReport(project.RootItem,r.report_wires,out var dirtyReportWires);
            if(dirtyReportWires)service.SaveProject();
            return result;
        }
        if(r.displays!=null){
            var result=SwapDisplays(project.RootItem,r.displays,out var displayChanges);
            if(displayChanges)service.SaveProject();
            return result;
        }
        if(r.alarms!=null){
            var result=ConfigureAlarms(project.RootItem,r.alarms,out var dirtyAlarms);
            if(dirtyAlarms)service.SaveProject();
            return result;
        }
        if(r.signal_archives!=null){
            var result=SignalArchive(project.RootItem,r.signal_archives,out var dirtyArchive);
            if(dirtyArchive)service.SaveProject();
            return result;
        }
        if(r.pen_change!=null){
            var result=ResizePen(project.RootItem,r.pen_change);
            service.SaveProject();
            return result;
        }
        if(r.design!=null){
            var result=DesignStep(project.RootItem,r.design,out var modified);
            if(modified)service.SaveProject();
            return result;
        }
        if(r.bundle!=null){
            var requests=r.bundle;
            Guard(requests.Length is >=1 and <=64 && requests.Select(x=>x.report).Distinct().Count()==requests.Length,"report set");
            var rows=new List<object>();bool dirty=false;
            Guard(!r.tolerate || requests.All(x=>x.changes==null),"inspection only");
            foreach(var request in requests){
                try {
                    var entry=ExistingReport(project.RootItem,request);
                    rows.Add(new {id=request.report,data=entry.Item1});
                    dirty|=entry.Item2;
                }catch(Exception e) when(r.tolerate) {
                    rows.Add(new {id=request.report,unavailable=e.GetType().Name});
                }
            }
            if(dirty)service.SaveProject();
            return rows;
        }
        if(r.existing!=null){
            var (result,edited)=ExistingReport(project.RootItem,r.existing);
            if(edited)service.SaveProject();
            return result;
        }
        if(r.matrix!=null){
            var (result,created)=MatrixRoot(project.RootItem,r.matrix);
            if(created)service.SaveProject();
            return new {created,result};
        }
        if(r.period!=null){
            var (result,changed)=PeriodRoot(project.RootItem,r.period);
            if(changed)service.SaveProject();
            return result;
        }
        if(r.assets!=null){
            var a=r.assets;
            if(a.feeds!=null){
                var linked=InstanceFeeds(project.RootItem,a,out bool linksChanged);
                if(linksChanged)service.SaveProject();
                return linked;
            }
            if(a.archives!=null){
                var snapshot=SignalArchive(project.RootItem,a.archives,out bool edits,a.template);
                if(edits)service.SaveProject();
                return snapshot;
            }
            if(a.seeds!=null)return AssetDependencies(project.RootItem,a);
            if(a.panel!=null && a.panel_owner_id.HasValue){
                var created=AddEquipmentPanel(project.RootItem,a);
                if(created)service.SaveProject();
                return new{created};
            }
            if(a.panel!=null)return Panel(project.RootItem,a.panel,true);
            if(a.defaults!=null){
                var summary=WriteDefaults(project.RootItem,a);
                service.SaveProject();
                return summary;
            }
            if(a.batch==null)return AssetSnapshot(project.RootItem,a.template);
            var response=WriteAssets(project.RootItem,a);
            if(a.batch.panel!=null)Panel(project.RootItem,a.batch.panel,false);
            service.SaveProject();
            return response;
        }
        if(r.logic!=null){
            var answer=InspectLogic(project.RootItem,r.logic);
            if(r.logic.changes?.Length>0 || r.logic.enumeration!=null)service.SaveProject();
            return answer;
        }
        if(r.programs==null)return Snapshot(r.id,null);
        Guard(r.programs.Length is >=1 and <=8 && r.programs.Distinct().Count()==r.programs.Length && r.target==0,"program set");
        var ops=r.operations??Array.Empty<Alter>();
        Guard(ops.Length<=32 && ops.All(op=>r.programs.Contains(op.program_id)),"batch size");
        object[] snapshots;
        using(var tx=ops.Length==0?null:project.ActionManager.CreateTransaction("Native diagram changes")){
            snapshots=r.programs.Select(id=>Snapshot(id,ops.Where(p=>p.program_id==id).ToArray())).ToArray();
            tx?.Commit();
        }
        if(ops.Length>0)service.SaveProject();
        return snapshots;
        object Snapshot(long program,Alter[] changes){
        var pou=project.RootItem.ProjectInstance.ItemById(program,RequestMode.WaitRequest);
        Guard(pou!=null && pou.ItemType.TypeName is Prefix+"ProgramFBD" or Prefix+"ProgramLD","select an FBD or LAD program");
        var scheme=pou.FindChildByRefNameSimple("Scheme");
        var links=pou.FindChildByRefNameSimple("Connections");
        var box=pou.FindChildByRefNameSimple("Parameters");
        ItemInstance Ref(ItemInstance x)=>x?.FollowLink(CommonLinks.Reference,LinkDirection.Forward).SingleOrDefault();
        bool editable=false;
        for(var a=pou;a!=null;a=a.Parent){
            if(a.Id==project.RootItem.FindChildByRefNameSimple("ObjectRoot").Id){editable=true;break;}
            if(Ref(a)!=null || a.ItemType.TypeName.Contains("InInstance"))break;
        }
        var wired=new HashSet<long>();
        object Port(ItemInstance x){
            if(x==null)return null;
            return new{id=x.Id,name=x.DisplayName,key=x.RefName,type=x.GetService<ValueTypeService>()?.ValueTypeString,
                access=x.GetPropertyValue("MasterSCADA.Var.AccessType")?.ToString()};
        }
        var edges=links.Childs.OrderBy(x=>x.Id).Select(x=>{
            var c=x.GetService<ItemConnectionService>();
            if(c.Target!=null)wired.Add(c.Target.Id);
            return new{id=x.Id,source=Port(c.Source),target=Port(c.Target),
                modifier=x.GetPropertyValue("MasterSCADA.Connection.Modifier")?.ToString()};
        }).ToArray();
        var edits=new Dictionary<long,(ItemInstance item,string field,string value)>();
        const string init="MasterSCADA.Var.InitialValue";
        bool Digits(string v)=>v!=null && System.Text.RegularExpressions.Regex.IsMatch(v,@"\A[1-9][0-9]{0,5}\z");
        object Pin(ItemInstance p,string type){
            string v=p.GetPropertyValue(init)?.ToString();
            bool free=!wired.Contains(p.Id) && !Providers(p).Any() && p.GetPropertyValue("MasterSCADA.Var.AccessType")?.ToString()=="Input";
            string field=(type,p.DisplayName) switch {
                ("DIV" or "MUL" or "ADD" or "SUB","IN2") when Digits(v)=>"constant",
                ("CTU" or "CTD" or "CTUD","PV") when Digits(v)=>"pv",
                ("TON" or "TOF" or "TP","PT") when v!=null && System.Text.RegularExpressions.Regex.IsMatch(v,@"\AT#[1-9][0-9]{0,5}ms\z")=>"pt",
                _=>null
            };
            if(!editable || !free)field=null;
            if(field!=null)edits.Add(p.Id,(p,field,v));
            bool literal=v!=null && System.Text.RegularExpressions.Regex.IsMatch(v,@"\A(?:-?[0-9]{1,18}([.,][0-9]{1,9})?|T#[0-9dhms.]{1,24}|True|False)\z");
            return new{port=Port(p),free,field,value=literal?v:null};
        }
        object Node(ItemInstance x,int depth){
            Guard(depth<=24,"ladder depth");
            var kind=x.ItemType.TypeName;
            var a=Ref(x);
            var tpl=a?.ItemType.TypeName==Prefix+"POUTypeDeclaration"?Ref(a):a;
            string type=tpl?.ItemType.TypeName;
            if(type?.StartsWith(Prefix+"FB.")==true)type=type.Substring((Prefix+"FB.").Length);
            bool device=kind is Prefix+"Contact" or Prefix+"Coil";
            string field=device?kind.Substring(Prefix.Length):null;
            string mode=device?x.GetPropertyValue(kind+"Type").ToString():null;
            if(device && editable && a!=null)edits.Add(x.Id,(x,field,mode));
            var ports=x.FindChildByRefNameSimple("Parameters")?.Childs.OrderBy(p=>p.Id).Select(p=>Pin(p,type)).ToArray();
            var children=kind is Prefix+"PowerBranch" or Prefix+"PowerLine"
                ?x.Childs.OrderBy(c=>c.SiblingIndex).Select(c=>Node(c,depth+1)).ToArray():null;
            return new{id=x.Id,kind,x.SiblingIndex,name=x.DisplayName,reference=a?.Id,template=tpl?.Id,type,
                field=editable && a!=null?field:null,value=mode,ports,children,
                x=x.GetPropertyValue("Designer.Layout.X"),y=x.GetPropertyValue("Designer.Layout.Y")};
        }
        var nodes=scheme.Childs.OrderBy(x=>x.SiblingIndex).Select(x=>Node(x,0)).ToArray();
        var snapshot=new{id=pou.Id,name=pou.DisplayName,language=pou.ItemType.TypeName==Prefix+"ProgramLD"?"LAD":"FBD",
            editable,pins=box.Childs.OrderBy(x=>x.Id).Select(Port).ToArray(),nodes,edges,targets=edits.Keys.OrderBy(i=>i).ToArray()};
        if(r.target!=0){
            Guard(editable && edits.ContainsKey(r.target),"unsupported or wired target");
            var (item,field,old)=edits[r.target];
            Guard(old==r.expected && old!=r.value,"stale field or unchanged");
            using(var tx=project.ActionManager.CreateTransaction("Offline diagram edit")){
                if(field=="Contact" || field=="Coil"){
                    Guard(r.value is "None" or "Inverse","modifier");
                    object mode=field=="Contact"?(object)Enum.Parse<ContactType>(r.value):Enum.Parse<CoilType>(r.value);
                    item.SetProperty(Prefix+field+"Type",mode);
                }else{
                    var v=field=="pt" && r.value.StartsWith("T#") && r.value.EndsWith("ms") ? r.value[2..^2]:r.value;
                    Guard(Digits(v) && int.Parse(v)<=(field=="pv"?32767:600000) && (field!="pt" || r.value=="T#"+v+"ms"),"literal");
                    item.SetProperty(init,r.value);
                }
                tx.Commit();
            }
            service.SaveProject();
        }
        if(changes?.Length>0){
            Guard(editable,"read-only diagram");
            AlterGraph(pou,scheme,links,box,changes);
        }
        return snapshot;
        }
    }
}
