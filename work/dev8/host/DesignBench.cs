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
partial class Probe{
    static (object,bool) DesignBench(ItemInstance root,DesignRequest request,bool verify){
        var owner=Resolve(root,new[]{"ProcessBench"});
        var pr=root.ProjectInstance.RootItem;
        var lib=Library(root,"ProjectLibrary");
        var win=Find(owner.FindChildByRefNameSimple("Resources").FindChildByRefNameSimple("Mnemoschemes"),"Panel",WindowType);
        var elements=win.FindChildByRefNameSimple("Elements");
        var sensor=Signal(root,new[]{"ProcessBench","Level"});
        var state=Providers(Signal(root,new[]{"ProcessBench","Fault"})).Single();
        Guard(state.DisplayName=="Fault","unexpected source");
        var convert=typeof(MasterSCADA.Scripts.Model.ObjectItem).Assembly.GetType("MasterSCADA.Scripts.Model.ItemConverter",true).GetMethod("GetItem",BindingFlags.Static|BindingFlags.Public);
        var model=(MasterSCADA.Scripts.Model.ObjectItem)convert.Invoke(null,new object[]{owner});
        if(request.seed_scale)foreach(var tag in request.seed_analog?new[]{"Level","Mirror"}:new[]{"Level"}){
            bool mirror=tag=="Mirror";
            var inputSignal=mirror?Signal(root,new[]{"ProcessBench",tag}):sensor;
            var signal=(MasterSCADA.Scripts.Model.AttributeItem)convert.Invoke(null,new object[]{inputSignal});
            if(!verify){
                using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Synthetic analog limits");
                signal.ScaleType="Шкала AI";
                var scale=(MasterSCADA.Scripts.Model.ScaleAIItem)signal.Scale;
                scale.Minimum=0;
                scale.Maximum=1200;
                if(request.seed_analog)scale.Unit="m";
                scale.Hi=mirror?900:850;
                scale.Lo=mirror?120:180;
                scale.UseHi=true;
                scale.UseLo=true;
                scale.ActiveHi=true;
                scale.ActiveLo=true;
                if(mirror){scale.HiPriority=560;scale.LoPriority=440;}
                scale.HiText="Synthetic upper limit";
                scale.LoText="Synthetic lower limit";
                tx.Commit();
            }
            var actual=(MasterSCADA.Scripts.Model.ScaleAIItem)signal.Scale;
            Guard(actual.UseHi && actual.UseLo && actual.Hi==(mirror?900:850) && actual.Lo==(mirror?120:180),"synthetic scale mismatch");
        }
        var records=new List<DesignNode>();
        void Add(string kind,ItemInstance it){
            Guard(it!=null && DesignKind(it)==kind,"unexpected control "+kind);
            var row=request.items.Single(x=>x.kind==kind);
            records.Add(new DesignNode(it.Id,kind,verify?null:row.fields));
        }
        Add("screen",win);
        Add("graphic",Find(elements,"Label",UsageType));
        ItemInstance Template(long id,string type){
            var x=pr.ProjectInstance.ItemById(id,RequestMode.WaitRequest);
            Guard(x?.ItemType.TypeName==type,"unknown Examples library type");
            return x;
        }
        foreach(var d in new[]{("trend",request.seed_analog?6784:8732,"MasterSCADA.View.ViewType",UsageType),("journal",7744,"MasterSCADA.View.JournalType",JournalUse)}){
            var prototype=Template(d.Item2,d.Item3);
            using var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("Bench widget");
            var widget=verify?Find(elements,d.Item1,d.Item4):ViewService.InsertControl(win,prototype);
            if(!verify){
                widget.DisplayName=d.Item1;
                widget.SetProperty("Designer.Layout.X",20d);widget.SetProperty("Designer.Layout.Y",d.Item1=="trend"?90d:390d);
                widget.SetProperty("Designer.Layout.Width",900d);widget.SetProperty("Designer.Layout.Height",270d);
                tx.Commit();
            }
            CheckReference(widget,prototype);
            if(!verify && d.Item1=="trend" && request.seed_pens){
                using var make=root.ProjectInstance.ActionManager.CreateTransaction("Synthetic test pens");
                var arr=InSAT.Framework.Core.Services.Item.PropertiesSet.ConditionalDescriptor.GetOrCreateLocalItem(widget,"PensData");
                Guard(arr!=null,"no PensData");
                foreach(var name in request.seed_analog?new[]{"Level","Raw","Mirror"}:new[]{"Fault","Low","Mid"}){
                    var sig=Signal(root,new[]{"ProcessBench",name});
                    var pen=arr.ManagementService.InsertChild(SchemeTypes.ArrayField);
                    Guard(pen!=null,"no pen");
                    var pin=RefField(pen);
                    Guard(CreateViewLinkService.Connect(pin,sig,true,null,true,false),"pen wire");
                    Guard(PenSource(PenInput(pin))?.Id==sig.Id,"pen reference");
                }
                make.Commit();
            }
            Add(d.Item1,widget);
        }
        using(var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("Bench archive")){
            var box=lib.FindChildByRefNameSimple("ArchiveTemplates");
            var arc=verify?Find(box,"Samples",HistoryType):lib.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(HistoryType));
            Guard(arc!=null,"archive create");
            var svc=sensor.GetService<InSAT.Framework.Core.Services.Item.ScaleType.ScaleTypeService>();
            if(!verify){
                arc.DisplayName="Samples";
                svc.ArchiveTemplateType=arc;
                sensor.SetProperty("MasterSCADA.Var.Historizing",true);
                if(request.seed_archive)foreach(var alias in new[]{"Raw","Fault","Interlock"}){
                    var raw=Signal(root,new[]{"ProcessBench",alias});
                    raw.GetService<InSAT.Framework.Core.Services.Item.ScaleType.ScaleTypeService>().ArchiveTemplateType=arc;
                    raw.SetProperty("MasterSCADA.Var.Historizing",true);
                }
                tx.Commit();
            }
            Guard(svc.ArchiveTemplateType?.Id==arc.Id && Convert.ToBoolean(sensor.GetPropertyValue("MasterSCADA.Var.Historizing")),"archive connection");
            if(request.seed_archive)foreach(var alias in new[]{"Raw","Fault","Interlock"}){
                var raw=Signal(root,new[]{"ProcessBench",alias});
                Guard(raw.GetService<InSAT.Framework.Core.Services.Item.ScaleType.ScaleTypeService>().ArchiveTemplateType?.Id==arc.Id &&
                    Convert.ToBoolean(raw.GetPropertyValue("MasterSCADA.Var.Historizing")),"second archive connection");
            }
            Add("archive",arc);
        }
        using(var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("Bench alarm")){
            var proto=Template(4237,"MasterSCADA.AlarmConditionType");
            var resources=owner.FindChildByRefNameSimple("Resources");
            var box=resources.Childs.SingleOrDefault(x=>x.ItemType.TypeName=="MasterSCADA.AlarmUsages");

            var alarm=verify?Find(box,"High",AlarmUse):model.AddAlarm("High").ItemInstance;
            Guard(alarm!=null,"alarm create");
            if(!verify){
                alarm.DisplayName="High";
                alarm.FindChildByRefNameSimple("Active").GetService<LinksManagementService>().SetLink(SchemeLinks.ReadValue,state,LinkDirection.Forward);
                tx.Commit();
            }
            CheckReference(alarm,proto);
            Guard(Providers(alarm.FindChildByRefNameSimple("Active")).Single().Id==state.Id,"alarm connection");
            Add("alarm",alarm);
        }
        if(request.seed_alarm){
            var trigger=Providers(Signal(root,new[]{"ProcessBench","Interlock"})).Single();
            Guard(trigger.DisplayName=="Interlock","unexpected alarm source");
            var box=owner.FindChildByRefNameSimple("Resources").Childs.Single(x=>x.ItemType.TypeName=="MasterSCADA.AlarmUsages");
            using var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("Synthetic second alarm");
            var extra=verify?Find(box,"InterlockTest",AlarmUse):model.AddAlarm("InterlockTest").ItemInstance;
            Guard(extra!=null,"second alarm create");
            if(!verify){
                extra.DisplayName="InterlockTest";
                extra.FindChildByRefNameSimple("Active").GetService<LinksManagementService>().SetLink(SchemeLinks.ReadValue,trigger,LinkDirection.Forward);
                tx.Commit();
            }
            CheckReference(extra,Template(4237,"MasterSCADA.AlarmConditionType"));
            Guard(Providers(extra.FindChildByRefNameSimple("Active")).Single().Id==trigger.Id,"second alarm connection");
            var settings=new Dictionary<string,JsonElement>{{"message",JsonSerializer.SerializeToElement("Bench interlock")},{"severity",JsonSerializer.SerializeToElement(6)}};
            records.Add(new DesignNode(extra.Id,"alarm",verify?null:settings));
        }
        var events=Template(72083,"MasterSCADA.System.EventsArchive");
        if(!verify){
            using var timer=root.ProjectInstance.ActionManager.CreateTransaction("Test archive interval");
            model.EventsArchiveRef=(MasterSCADA.Scripts.Model.EventsArchiveItem)convert.Invoke(null,new object[]{events});
            events.SetProperty("MasterSCADA.Archive.AutoSave",true);
            SetDesign(events,"MasterSCADA.Archive.AutoSaveInterval",JsonSerializer.SerializeToElement(1000));
            timer.Commit();
        }
        Guard(Convert.ToBoolean(events.GetPropertyValue("MasterSCADA.Archive.AutoSave")),"test archive autosave");
        Guard(model.EventsArchiveRef?.Id==events.Id,"event archive binding");
        var output=DesignStep(pr,new DesignRequest(records.ToArray(),true,true),out var changed);
        return (output,!verify);
    }
}
