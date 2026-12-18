using System;
using System.Linq;
using InSAT.Framework.Core.DataModel.Instances;
using InSAT.Framework.Core.DataModel.Types;
using InSAT.Framework.Core.Services.Item.LinksManagement;
using MasterSCADA.Scheme.Common;
using MasterSCADA.Scheme.Services.ValueType;
partial class Probe {
    static (object,bool) Sim(ItemInstance root,Step step,bool verify){
        var owner=Resolve(root,new[]{"Стенд"});
        using var tx=verify?null:root.ProjectInstance.ActionManager.CreateTransaction("Simulation");
        var prog=owner.FindChildByRefNameSimple("Resources").Childs.FirstOrDefault(x=>x.ItemType.TypeName=="MasterSCADA.Program.Programs");
        var st=prog?.Childs.FirstOrDefault(x=>x.DisplayName=="SimLogic");
        bool created=st==null;
        if(created && verify)throw new Exception("No simulation");
        if(created) {
            st=owner.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType("MasterSCADA.Program.ProgramST"))??throw new Exception("ST failed");
            st.DisplayName="SimLogic";
        }
        if(st.ItemType.TypeName!="MasterSCADA.Program.ProgramST")throw new Exception("Expected ST");
        var box=st.Childs.Single(x=>x.ItemType.TypeName.EndsWith(".POUParametersNode"));
        foreach(var tag in step.parameters){
            var name=tag.name;
            bool output=tag.value!="input";
            var attr=tag.value=="internal"?null:Find(owner,name,Attr)??throw new Exception("Missing "+name);
            var pin=Find(box,name,"MasterSCADA.Program.Param");
            if(created && pin==null){
                pin=box.ManagementService.InsertAutoChild(TypesManager.Instance.GetItemType("MasterSCADA.Program.Param"))??throw new Exception("pin failed");
                pin.DisplayName=name;
                pin.SetProperty("MasterSCADA.Var.AccessType",output?1:0);
                pin.GetService<ValueTypeService>().ValueTypeString=tag.type;
                if(attr!=null)(output?attr:pin).GetService<LinksManagementService>().SetLink(SchemeLinks.ReadValue,output?pin:attr,LinkDirection.Forward);
            }
            if(pin==null || pin.GetService<ValueTypeService>().ValueTypeString!=tag.type ||
               Convert.ToInt32(pin.GetPropertyValue("MasterSCADA.Var.AccessType"))!=(output?1:0) ||
               (attr!=null && Providers(output?attr:pin).Single().Id!=(output?pin:attr).Id))
                throw new Exception("Conflicting pin "+name);
        }
        var body=st.Childs.Single(x=>x.ItemType.TypeName.EndsWith(".POUAlgoritm.ST"));
        if(created){body.SetProperty("Designer.Font.Text",step.algorithm);tx.Commit();}
        if(body.GetPropertyValue("Designer.Font.Text")?.ToString()?.Replace("\r","")!=step.algorithm.Replace("\r",""))
            throw new Exception("Simulation body mismatch");
        return (new{created,program_id=st.Id,pins=step.parameters.Length},created);
    }
}
