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

public class Progress : DispatchProxy
{
    readonly UIServiceStub original = new();
    protected override object Invoke(MethodInfo method, object[] args)
    {
        if (method.Name == "ShowProgressWindow")
        {
            Console.WriteLine(args[0]);
            args[2] = (Action)(() => {});
            return null;
        }
        return method.Invoke(original, args);
    }
}

record Tag(string name, string type, string value);
record Graphic(string name,string kind,int x,int y,int width,int height,string fill,string text,string color,int font_size);
record HmiInput(string[] source,string element,string property);
record Command(string element,string[] target);
record Step(string op, string name, string[] parent, Tag[] parameters, string[] source, string[] target,string template,int width,int height,string background,Graphic[] elements,HmiInput[] bindings,Command[] commands, string algorithm, StUnit unit,GraphSpec graph,GraphSpec previous,ShapeSpec[] shapes=null,Tag[] samples=null,Tag[] flags=null,Sheet sheet=null,PeriodDef[] periods=null,TableSpec matrix=null,FilterClause[] reportFilters=null,DesignRequest design=null);
record Request(Step[] steps);

partial class Probe
{
    [STAThread]
    static int Main(string[] args)
    {
        Console.InputEncoding = new UTF8Encoding(false);
        Console.OutputEncoding = new UTF8Encoding(false);
        AssemblyLoadContext.Default.Resolving += (ctx,n) => {
            var file = Path.Combine(AppContext.BaseDirectory,n.Name+".dll");
            return File.Exists(file) ? ctx.LoadFromAssemblyPath(file) : null;
        };
        try {
            var result = Run(args);
            Console.WriteLine("MCP_RESULT " + JsonSerializer.Serialize(result));
            return 0;
        } catch (Exception e) {
            Console.Error.WriteLine(e);
            return 1;
        }
    }

    static ItemInstance Find(ItemInstance parent, string name, string type)
    {
        var item = parent.Childs.SingleOrDefault(x =>
            string.Equals(x.DisplayName, name, StringComparison.OrdinalIgnoreCase));
        if (item != null && (item.DisplayName != name || item.ItemType.TypeName != type))
            throw new Exception("Name or type conflict: "+name);
        return item;
    }

    static string Canonical(string type, string value) => type switch {
        "BOOL" => bool.Parse(value).ToString(),
        "INT" => short.Parse(value,CultureInfo.InvariantCulture).ToString(CultureInfo.InvariantCulture),
        "LINT" => long.Parse(value,CultureInfo.InvariantCulture).ToString(CultureInfo.InvariantCulture),
        "LREAL" => double.Parse(value.Replace(',','.'),NumberStyles.Float,CultureInfo.InvariantCulture).ToString("R",CultureInfo.InvariantCulture),
        "DWORD" => uint.Parse(value,CultureInfo.InvariantCulture).ToString(CultureInfo.InvariantCulture),
        "DINT" => int.Parse(value,CultureInfo.InvariantCulture).ToString(CultureInfo.InvariantCulture),
        "REAL" => float.Parse(value.Replace(',','.'),NumberStyles.Float,CultureInfo.InvariantCulture).ToString("R",CultureInfo.InvariantCulture),
        _ => throw new Exception("Unsupported parameter type")
    };

    static void Check(ItemInstance child, Tag tag)
    {
        var v = child.GetService<ValueTypeService>();
        if (v.ValueTypeString != tag.type || Canonical(tag.type,v.ValueString) != Canonical(tag.type,tag.value))
            throw new Exception($"Conflict for {tag.name}: {v.ValueTypeString}={v.ValueString}, expected {tag.type}={tag.value}");
    }

    static object Run(string[] args)
    {
        var mode = args.SingleOrDefault() ?? "";
        if(mode=="check_filters")return CheckFilters(JsonSerializer.Deserialize<ProofFilters>(Console.In.ReadToEnd()));
        if(mode=="period_sums")return CheckSums(JsonSerializer.Deserialize<double[]>(Console.In.ReadToEnd()));
        if(mode=="period_export")return ExportHistory(JsonSerializer.Deserialize<PeriodOutput>(Console.In.ReadToEnd()));
        if(mode=="report_sample")return PrintSample(JsonSerializer.Deserialize<ProofInput>(Console.In.ReadToEnd()));
        var bin = AppContext.BaseDirectory;
        var lab = Path.GetFullPath(Path.Combine(bin,".."));
        var folder = Path.Combine(lab,"demo");
        if(mode=="native")return Native(bin,lab);
        Request req = null;
        if (mode != "baseline") {
            if (mode is not ("apply" or "verify" or "compile")) throw new Exception("Invalid operation");
            var job = Guid.ParseExact(Environment.GetEnvironmentVariable("MS4_JOB"),"N");
            folder = Path.Combine(lab,"jobs",job.ToString("N"));
            req = JsonSerializer.Deserialize<Request>(Console.In.ReadToEnd());
        }
        if (!File.Exists(Path.Combine(folder,"Examples","Examples.fdb"))) throw new Exception("Missing demo");
        CoreInitializer.InitializeIfNeed(bin,Path.Combine(lab,"user"));
        SystemServices.Instance.AddService(typeof(IUIServiceBase),DispatchProxy.Create<IUIServiceBase,Progress>(),true);
        var info = new ProjectInfo("Examples",folder) { StoreTypeName="FirebirdStore" };
        using var store = info.CreateStoreInstance();
        var service = store.StoreService;
        using var project = service.OpenProject();
        var root = project.RootItem.FindChildByRefNameSimple("ObjectRoot");
        if (root == null || project.Name != "Examples" || service.OpenedAsReadOnly)
            throw new Exception("Unexpected demo state");
        if (mode == "baseline") {
            service.SaveProject();
            return new { baseline=true };
        }
        if(mode=="compile") {
            var arm=project.RootItem.FindChildByRefNameSimple("SystemRoot").Childs.Single(x=>x.ItemType.TypeName=="MasterSCADA.System.Controller");
            if(arm.Id!=72005 || arm.DisplayName!="АРМ 1") throw new Exception("Unknown controller");
            var compiler=arm.GetService<MasterSCADA.Controllers.Services.ConfigurationService.ControllerConfigurationService>();
            compiler.CustomFolderPath=Path.Combine(folder,"build");
            compiler.ImitationMode=true;
            var ok=compiler.CheckControllerConfig() && compiler.SaveControllerConfig();
            foreach(var err in compiler.Errors) Console.Error.WriteLine(err.Type+" "+err.GetType().GetProperty("Message")?.GetValue(err)+" "+err.ToString());
            if(!ok || compiler.HasErrors) throw new Exception("Compilation failed");
            return new {compiled=true,compiler.HasWarnings,compiler.ImitationMode,compiler.FolderPath};
        }
        var results = new List<object>();
        var verify = mode == "verify";
        bool changed = false;
        foreach(var step in req.steps) {
            try {
                var (row,edited) = step.op switch {
                    "report" or "report_list" or "report_read"=>ReportStep(root,step,verify),
                    "matrix_test"=>MatrixTest(root,step.matrix,verify),
                    "design_test"=>DesignBench(root,step.design,verify),
                    "archive_test"=>ArchiveTest(root,step.periods,verify),
                    "filter_test"=>FilterBench(root,step.name,step.reportFilters,verify),
                    "sample_objects"=>FixtureInstances(root,step,verify),
                    "shapes"=>FixtureShapes(root,step,verify),
                    "graph"=>Graph(root,step,verify),
                    "structured"=>Structured(root,step,verify),
                    "sim"=>Sim(root,step,verify),
                    "sim_buttons"=>Commands(root,step,verify),
                    "isolate_example"=>IsolateExample(root,verify),
                    "startup"=>Startup(root,step,verify),
                    "commands"=>Commands(root,step,verify),
                    "bind"=>Bind(root,step,verify),
                    "instance"=>Instance(root,step,verify),
                    "screen"=>Screen(root,step,verify),
                    "link"=>Connect(root,step,verify),
                    _=>Insert(root,step,verify)
                };
                results.Add(row);
                changed |= edited;
            } catch(Exception ex) { throw new Exception($"Step {results.Count+1} ({step.op}): {ex.Message}",ex); }
        }
        if (changed) service.SaveProject();
        return new { changed, results };
    }

    static ItemInstance Signal(ItemInstance root,string[] path)
    {
        var item=root;
        foreach(var part in path.SkipLast(1)) {
            item=item.Childs.SingleOrDefault(n=>n.DisplayName==part)
                ?? throw new Exception("Source path not found: "+part);
            if(item.ItemType.TypeName is not (Obj or Group or InstanceType or "GroupItemInInstance" or "MasterSCADA.ObjectInInstance"))
                throw new Exception("Unsupported source path");
        }
        return Find(item,path.Last(),Attr) ?? throw new Exception("Signal not found: "+path.Last());
    }

    // The stock API example needs an extra FBWithStruct module absent in the demo Runtime.
    static (object,bool) IsolateExample(ItemInstance root,bool verify)
    {
        var sample=Find(root,"Объект 1",Obj);
        if(sample==null || sample.Id!=130418) throw new Exception("Unexpected Examples fixture");
        const string key="MasterSCADA.Program.DisableExecution";
        var changed=!Convert.ToBoolean(sample.GetPropertyValue(key));
        if(changed) {
            if(verify) throw new Exception("Example isolation missing");
            using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Isolate stock Examples API test");
            sample.SetProperty(key,true);
            tx.Commit();
        }
        if(!Convert.ToBoolean(sample.GetPropertyValue(key))) throw new Exception("Example isolation failed");
        return (new {kind="isolate_example",id=sample.Id,disabled=true,added=changed?new[]{"DisableExecution"}:Array.Empty<string>()},changed);
    }

    static (object,bool) Startup(ItemInstance root,Step step,bool verify)
    {
        var owner=Resolve(root,step.parent);
        var windows=owner.FindChildByRefNameSimple("Resources")?.FindChildByRefNameSimple("Mnemoschemes");
        var view=windows==null?null:Find(windows,step.name,WindowType);
        if(view==null) throw new Exception("Window not found");
        var arm=root.ProjectInstance.RootItem.FindChildByRefNameSimple("SystemRoot").Childs
            .Single(x=>x.ItemType.TypeName=="MasterSCADA.System.Controller");
        var screen=arm.FindChildByRefNameSimple("GroupHMI").FindChildByRefNameSimple("MainScreen");
        if(arm.DisplayName!="АРМ 1" || screen.ItemType.TypeName!="MasterSCADA.View.Screen")
            throw new Exception("Unexpected demo screen");
        var existing=screen.FollowLink(CommonLinks.Reference,LinkDirection.Forward).SingleOrDefault();
        if(existing==null) {
            if(verify) throw new Exception("Missing start window");
            using var tx=root.ProjectInstance.ActionManager.CreateTransaction("Demo start window");
            screen.GetService<LinksManagementService>().SetLink(CommonLinks.Reference,view,LinkDirection.Forward);
            tx.Commit();
        }
        CheckReference(screen,view);
        return (new {created=existing==null,kind="startup",id=view.Id,screen_id=screen.Id,controller_id=arm.Id},existing==null);
    }

    static (object,bool) Commands(ItemInstance root,Step step,bool verify)
    {
        var owner=Resolve(root,step.parent);
        var windows=owner.FindChildByRefNameSimple("Resources")?.FindChildByRefNameSimple("Mnemoschemes");
        var view=windows==null?null:Find(windows,step.name,WindowType);
        if(view==null) throw new Exception("Window not found");
        var elements=view.FindChildByRefNameSimple("Elements");
        var conns=view.FindChildByRefNameSimple("Connections");
        var added=new List<string>();
        var results=new List<object>();
        using var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("MCP demo commands");
        foreach(var b in step.commands) {
            var dest=Signal(root,b.target);
            var equipment=dest.Parent;
            bool toggle=false;
            if(step.op=="sim_buttons"){
                if(owner.DisplayName!="Стенд" || equipment.Id!=owner.Id || Providers(dest).Any()
                   || dest.GetService<ValueTypeService>().ValueTypeString!="BOOL" ||
                   !dest.DisplayName.StartsWith("Cmd",StringComparison.Ordinal))
                    throw new Exception("Not a local simulation button");
            } else {
            if(equipment.ItemType.TypeName!=InstanceType || equipment.Parent.Id!=owner.Id ||
               dest.GetService<ValueTypeService>().ValueTypeString!="BOOL" || Providers(dest).Any())
                throw new Exception("Expected a local, unconnected equipment input");
            var template=equipment.FollowLink(CommonLinks.Reference,LinkDirection.Forward).Single();
            var allowed=template.DisplayName switch {
                "Насос"=>dest.DisplayName is "Пуск" or "Стоп" or "РМУ",
                "Задвижка"=>dest.DisplayName is "УпрОткрыть" or "УпрЗакрыть" or "УпрОстановить" or "РМУ",
                _=>false
            };
            if(!allowed) throw new Exception("Not a demo command input: "+dest.DisplayName);
            CheckReference(equipment,Library(root,"BaseObjects","ObjectRoot",template.DisplayName));
            toggle=dest.DisplayName=="РМУ";
            }
            var button=Find(elements,b.element,UsageType) ?? throw new Exception("Button not found: "+b.element);
            CheckReference(button,Library(root,"HMI","Mnemoschemes","Диалог",toggle?"Кнопка с фиксацией":"Кнопка"));
            const string key="Designer.Layout.IsChecked";
            var local=button.FindChildByRefNameSimple("Parameters").Childs.SingleOrDefault(c=>c.RefName==key);
            if(local==null && !verify)
                local=InSAT.Framework.Core.Services.Item.PropertiesSet.ConditionalDescriptor.GetOrCreateLocalItem(button,key);
            if(local==null) throw new Exception("Missing button state");
            ItemInstance Out()=>local.FollowLink(SchemeLinks.InLink,LinkDirection.Forward).SingleOrDefault();
            ItemInstance In()=>dest.FollowLink(SchemeLinks.OutLink,LinkDirection.Backward).SingleOrDefault();
            if(Out()==null && In()==null && !verify) {
                CreateViewLinkService.Connect(local,dest,true,null,false,true);
                added.Add(b.element);
            }
            var conn=Out();
            if(conn==null || conn.Parent.Id!=conns.Id || conn.Id!=In()?.Id ||
               conn.FollowLink(SchemeLinks.InLink,LinkDirection.Backward).Single().Id!=local.Id ||
               conn.FollowLink(SchemeLinks.OutLink,LinkDirection.Forward).Single().Id!=dest.Id ||
               local.FollowLink(SchemeLinks.OutLink,LinkDirection.Backward).Any())
                throw new Exception("Command conflict: "+b.element);
            results.Add(new {b.element,button_id=button.Id,property=key,parameter_id=local.Id,connection_id=conn.Id,
                b.target,target_id=dest.Id,action=toggle?"toggle":"momentary"});
        }
        if(added.Count>0) tx.Commit();
        return (new {created=false,added,kind="hmi_commands",id=view.Id,commands=results},added.Count>0);
    }

    static (object,bool) Bind(ItemInstance root, Step step, bool verify)
    {
        var owner=Resolve(root,step.parent);
        var windows=owner.FindChildByRefNameSimple("Resources")?.FindChildByRefNameSimple("Mnemoschemes");
        var view=windows==null?null:Find(windows,step.name,WindowType);
        if(view==null) throw new Exception("Window not found: "+step.name);
        var elements=view.FindChildByRefNameSimple("Elements");
        var connections=view.FindChildByRefNameSimple("Connections");
        var added=new List<string>();
        var results=new List<object>();
        using var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("MCP HMI inputs");
        foreach(var b in step.bindings) {
            var src=Signal(root,b.source);
            var dest=Find(elements,b.element,UsageType) ?? throw new Exception("Element not found: "+b.element);
            var type=src.GetService<ValueTypeService>().ValueTypeString;
            string key=b.property switch {
                "mode" when type=="BaseObjects.Mode" && b.source.TakeLast(2).SequenceEqual(new[]{"Состояния","Режим"}) && src.Parent.Parent.ItemType.TypeName==InstanceType => "Designer.Font.Text",
                "visible" when type=="BOOL"=>"Designer.Layer.IsVisible",
                "text" when type is "INT" or "DINT" or "REAL" or "STRING" or "BOOL"=>"Designer.Font.Text",
                _=>throw new Exception("Incompatible signal type: "+type)
            };
            if(b.property is "text" or "mode") CheckReference(dest,Library(root,"HMI","Mnemoschemes","Диалог","Текст"));
            var pars=dest.FindChildByRefNameSimple("Parameters");
            var local=pars.Childs.SingleOrDefault(c=>c.RefName==key);
            if(local==null && !verify)
                local=InSAT.Framework.Core.Services.Item.PropertiesSet.ConditionalDescriptor.GetOrCreateLocalItem(dest,key);
            if(local==null) throw new Exception("Missing usage property: "+key);
            ItemInstance Input()=>local.FollowLink(SchemeLinks.OutLink,LinkDirection.Backward).SingleOrDefault();
            if(Input()==null && !verify) {
                CreateViewLinkService.Connect(local,src,true,null,true,false);
                added.Add(b.element+"."+b.property);
            }
            var conn=Input() ?? throw new Exception("No input for "+b.element);
            if(conn.Parent.Id!=connections.Id || conn.FollowLink(SchemeLinks.InLink,LinkDirection.Backward).SingleOrDefault()?.Id!=src.Id
                || conn.FollowLink(SchemeLinks.OutLink,LinkDirection.Forward).SingleOrDefault()?.Id!=local.Id)
                throw new Exception("Binding source conflict: "+b.element);
            if(local.FollowLink(SchemeLinks.InLink,LinkDirection.Forward).Any())
                throw new Exception("Unexpected reverse binding: "+b.element);
            results.Add(new {b.source,signal_id=src.Id,type,b.element,element_id=dest.Id,property=key,parameter_id=local.Id,connection_id=conn.Id});
        }
        if(added.Count!=0) tx.Commit();
        return (new {created=false,added,kind="hmi_inputs",id=view.Id,bindings=results},added.Count!=0);
    }

    const string InstanceType="MasterSCADA.ObjectInstance";
    const string WindowType="MasterSCADA.View.ViewDeclarationInObject";
    const string UsageType="MasterSCADA.View.ViewUsage";
    static ItemInstance Library(ItemInstance root,params string[] names)
    {
        var node=root.ProjectInstance.RootItem.FindChildByRefNameSimple("LibraryRoot");
        foreach (var part in names)
            node=node.Childs.SingleOrDefault(c=>c.RefName==part || c.DisplayName==part)
                ?? throw new Exception("Library entry not found: "+part);
        return node;
    }

    static void CheckReference(ItemInstance item,ItemInstance template)
    {
        if(item.FollowLink(CommonLinks.Reference,LinkDirection.Forward).SingleOrDefault()?.Id!=template.Id)
            throw new Exception("Wrong library reference: "+item.DisplayName);
    }

    static (object,bool) Instance(ItemInstance root,Step step,bool verify)
    {
        var parent=Resolve(root,step.parent);
        var template=Library(root,"BaseObjects","ObjectRoot",step.template);
        if(template.ItemType.TypeName!=Obj) throw new Exception("Expected a BaseObjects object type");
        var item=Find(parent,step.name,InstanceType);
        bool created=item==null;
        if(created) {
            if(verify) throw new Exception("Instance disappeared");
            using var tx=root.ProjectInstance.ActionManager.CreateTransaction("MCP library instance");
            item=parent.ManagementService.InsertInheritedCopy(template,TypesManager.Instance.GetItemType(InstanceType),
                    CommonLinks.Reference,null,null,null) ?? throw new Exception("Cannot instantiate type");
            item.DisplayName=step.name;
            tx.Commit();
        }
        CheckReference(item,template);
        if(item.Parent.Id!=parent.Id || item.DisplayName!=step.name) throw new Exception("Wrong instance path");
        var attributes=item.Childs.Where(c=>c.ItemType.TypeName==Attr)
            .OrderBy(c=>c.Id).Select(c=>new {id=c.Id,name=c.DisplayName}).ToArray();
        return (new {created,kind=InstanceType,id=item.Id,name=item.DisplayName,parent_id=parent.Id,
                     library="BaseObjects",step.template,template_id=template.Id,attributes},created);
    }

    static void Property(ItemInstance item,string key,object expected,bool write)
    {
        if(write) item.SetProperty(key,expected);
        // A bound label displays its signal. Validate the stored caption independently.
        object actual=key=="Designer.Font.Text" ? item.FindPropertyValue(key) : SizeHelper.GetPropValue<object>(item,key);
        bool ok=actual!=null && (expected is string s ? actual.ToString()==s :
            Convert.ToDouble(actual,CultureInfo.InvariantCulture)==Convert.ToDouble(expected,CultureInfo.InvariantCulture));
        if(!ok) throw new Exception($"Mismatch {item.DisplayName} {key}: {actual} expected {expected}");
    }

    static (object,bool) Screen(ItemInstance root,Step step,bool verify)
    {
        var owner=Resolve(root,step.parent);
        if(owner.ItemType.TypeName!=Obj) throw new Exception("Window owner must be an object");
        var resources=owner.FindChildByRefNameSimple("Resources");
        var windows=resources?.FindChildByRefNameSimple("Mnemoschemes");
        var view=windows==null ? null : Find(windows,step.name,WindowType);
        var created=view==null;
        if(created && verify) throw new Exception("Window not found after save");
        var added=new List<string>();
        var elements=new List<object>();
        using var tx=verify ? null : root.ProjectInstance.ActionManager.CreateTransaction("MCP HMI");
        if(created) {
            view=owner.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(WindowType))
                ?? throw new Exception("Cannot create window");
            view.DisplayName=step.name;
        }
        if(view.Parent.Parent.Parent.Id!=owner.Id || view.DisplayName!=step.name)
            throw new Exception("Unexpected window path");
        Property(view,"Designer.Layout.Width",(double)step.width,created);
        Property(view,"Designer.Layout.Height",(double)step.height,created);
        Property(view,"Designer.Element.Fill",step.background,created);
        var container=view.FindChildByRefNameSimple("Elements") ?? throw new Exception("Missing Elements");
        foreach(var e in step.elements) {
            var template=Library(root,"HMI","Mnemoschemes",e.kind is "Текст" or "Кнопка" or "Кнопка с фиксацией"?"Диалог":"Примитивы",e.kind);
            var item=Find(container,e.name,UsageType);
            var insert=item==null;
            if(insert) {
                if(verify) throw new Exception("Element missing: "+e.name);
                item=ViewService.InsertControl(view,template) ?? throw new Exception("Cannot insert "+e.kind);
                item.DisplayName=e.name;
                added.Add(e.name);
            }
            if(item.Parent.Id!=container.Id || item.DisplayName!=e.name) throw new Exception("Wrong element path");
            CheckReference(item,template);
            Property(item,"Designer.Layout.X",(double)e.x,insert);
            Property(item,"Designer.Layout.Y",(double)e.y,insert);
            Property(item,"Designer.Layout.Width",(double)e.width,insert);
            Property(item,"Designer.Layout.Height",(double)e.height,insert);
            Property(item,"Designer.Element.Fill",e.fill,insert);
            Property(item,"Designer.Element.BorderThickness",0d,insert);
            if(e.kind is "Текст" or "Кнопка" or "Кнопка с фиксацией") {
                Property(item,"Designer.Font.Text",e.text,insert);
                Property(item,"Designer.Font.Stroke",e.color,insert);
                Property(item,"Designer.Font.Size",(double)e.font_size,insert);
            }
            elements.Add(new {id=item.Id,e.name,e.kind,template_id=template.Id,e.x,e.y,e.width,e.height,
                z=SizeHelper.GetPropValue<double>(item,"Designer.Layout.Z")});
        }
        if(!verify && (created || added.Count>0)) tx.Commit();
        return (new {created,added,kind=WindowType,id=view.Id,owner_id=owner.Id,name=view.DisplayName,
                     step.width,step.height,step.background,elements},created || added.Count>0);
    }

    const string Obj = "MasterSCADA.Object", Attr = "MasterSCADA.Attribute", Group = "GroupItem";

    static ItemInstance Resolve(ItemInstance root, IEnumerable<string> path)
    {
        var node=root;
        foreach (var part in path) {
            var next=node.Childs.SingleOrDefault(c=>c.DisplayName==part);
            if (next==null || next.ItemType.TypeName is not (Obj or Group))
                throw new Exception("Object or group not found: "+part);
            node=next;
        }
        return node;
    }

    static (object,bool) Insert(ItemInstance root,Step step,bool verify)
    {
        if(step.op is not ("object" or "parameter" or "group")) throw new Exception("Invalid node operation");
        var parent=Resolve(root,step.parent);
        var kind=step.op=="group" ? Group : Obj;
        var item=Find(parent,step.name,kind);
        var created=item==null;
        if(created && (verify || step.op=="parameter")) throw new Exception("Object not found: "+step.name);
        if(kind==Group && step.parameters.Length!=0) throw new Exception("Parameters require an object");
        var missing=new List<Tag>();
        foreach(var tag in step.parameters) {
            var child=created ? null : Find(item,tag.name,Attr);
            if(child==null) missing.Add(tag);
            else Check(child,tag);
        }
        if(verify && missing.Count>0) throw new Exception("Missing parameter after save");
        bool edited=created || missing.Count>0;
        if(edited) {
            using var tx=root.ProjectInstance.ActionManager.CreateTransaction("MCP Examples");
            if(created) {
                item=parent.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType(kind))
                    ?? throw new Exception("Editor does not allow "+kind+" in "+parent.DisplayName);
                item.DisplayName=step.name;
            }
            foreach(var tag in missing) {
                var child=item.ManagementService.InsertAutoChild(SchemeTypes.Attribute)
                    ?? throw new Exception("Cannot insert "+tag.name);
                child.DisplayName=tag.name;
                var val=child.GetService<ValueTypeService>();
                val.ValueTypeString=tag.type;
                val.ValueString=tag.value;
                Check(child,tag);
            }
            tx.Commit();
        }
        if(item.Parent.Id!=parent.Id || item.DisplayName!=step.name || item.ItemType.TypeName!=kind)
            throw new Exception("Unexpected parent, name or type");
        var parameters=step.parameters.Select(tag=>{
            var child=Find(item,tag.name,Attr) ?? throw new Exception("Missing "+tag.name);
            Check(child,tag);
            var v=child.GetService<ValueTypeService>();
            return new {id=child.Id,tag.name,tag.type,value=Canonical(tag.type,v.ValueString)};
        }).ToArray();
        return (new {created,added=missing.Select(t=>t.name).ToArray(),id=item.Id,name=item.DisplayName,
                     kind,parent_id=parent.Id,path=step.parent.Append(step.name).ToArray(),parameters},edited);
    }

    static ItemInstance Parameter(ItemInstance root,string[] path)
    {
        var owner=Resolve(root,path.SkipLast(1));
        if(owner.ItemType.TypeName!=Obj) throw new Exception("Expected object before parameter");
        return Find(owner,path.Last(),Attr) ?? throw new Exception("Parameter not found: "+path.Last());
    }

    // In the editor ReadValue is stored as consumer -> provider.
    static IEnumerable<ItemInstance> Providers(ItemInstance receiver) =>
        receiver.FollowLink(SchemeLinks.ReadValue,LinkDirection.Forward);

    static (object,bool) Connect(ItemInstance root,Step step,bool verify)
    {
        var src=Parameter(root,step.source);
        var dst=Parameter(root,step.target);
        return ConnectParameters(root,src,dst,step.source,step.target,verify);
    }
    static (object,bool) ConnectParameters(ItemInstance root,ItemInstance src,ItemInstance dst,string[] source,string[] target,bool verify)
    {
        if(src.Id==dst.Id) throw new Exception("Self-link rejected");
        var type=src.GetService<ValueTypeService>().ValueTypeString;
        if(type is not ("BOOL" or "INT" or "DINT" or "REAL") ||
           type!=dst.GetService<ValueTypeService>().ValueTypeString)
            throw new Exception("Incompatible parameter types");
        var providers=Providers(dst).ToList();
        if(providers.Any(p=>p.Id!=src.Id) || providers.Count>1) throw new Exception("Target already has another source");
        bool created=providers.Count==0;
        if(created) {
            if(verify) throw new Exception("Missing ReadValue after save");
            var stack=new Stack<ItemInstance>();
            stack.Push(src);
            var seen=new HashSet<long>();
            while(stack.Count>0) {
                var p=stack.Pop();
                if(p.Id==dst.Id) throw new Exception("ReadValue cycle rejected");
                if(!seen.Add(p.Id)) continue;
                foreach(var next in Providers(p)) stack.Push(next);
            }
            using var tx=root.ProjectInstance.ActionManager.CreateTransaction("MCP ReadValue");
            dst.GetService<LinksManagementService>().SetLink(SchemeLinks.ReadValue,src,LinkDirection.Forward);
            if(Providers(dst).SingleOrDefault()?.Id!=src.Id) throw new Exception("Editor rejected ReadValue");
            tx.Commit();
        }
        if(!src.FollowLink(SchemeLinks.ReadValue,LinkDirection.Backward).Any(x=>x.Id==dst.Id))
            throw new Exception("ReadValue reverse index mismatch");
        return (new {created,kind="MasterSCADA.ReadValue",source_id=src.Id,target_id=dst.Id,
                     source,target,type},created);
    }
}
