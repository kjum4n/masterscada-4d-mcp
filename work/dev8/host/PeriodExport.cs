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

using MasterSCADA.Report.Common;
using MasterSCADA.Report.Services.Report;
using Stimulsoft.Base.Drawing;
using Stimulsoft.Report;
using Stimulsoft.Report.Components;
using Stimulsoft.Report.Components.TextFormats;
using Stimulsoft.Report.Dictionary;
using System.Drawing;

record PeriodRow(string time,int valid,int rejected,int gaps,double? minimum,double? maximum,double? mean,double? sum,double? counter);
record PeriodOutput(PeriodDef spec,string zone,string origin,string warning,string note,PeriodRow[] buckets,PeriodRow total,double?[] trend,string format);
partial class Probe {
    // Only calculated values and literal labels go to a fresh Stimulsoft document.
    static object ExportHistory(PeriodOutput input){
        var spec=input.spec;
        using var rep=new StiReport();
        rep.CalculationMode=StiCalculationMode.Interpretation;
        var page=rep.Pages[0];
        var blue=Color.FromArgb(35,59,80);
        var light=Color.FromArgb(232,241,246);
        var accent=Color.FromArgb(51,107,135);
        int num=0;
        void Cell(string s,double x,double y,double w,double h,int size,Color background,bool bold=false,
                  Color? color=null,bool left=false,double? numeric=null){
            var cell=new StiText(){Name="Part"+(++num),Left=x,Top=y,Width=w,Height=h,
                Font=new Font("Arial",size,bold?FontStyle.Bold:FontStyle.Regular),
                HorAlignment=left?StiTextHorAlignment.Left:StiTextHorAlignment.Center,
                VertAlignment=StiVertAlignment.Center,
                Brush=new StiSolidBrush(background),TextBrush=new StiSolidBrush(color??blue)};
            cell.Text.Value=s;
            if(numeric.HasValue){
                cell.ExcelValue.Value=numeric.Value.ToString("R",CultureInfo.InvariantCulture);
                cell.TextFormat=new StiNumberFormatService(){DecimalDigits=s.Contains(',')||s.Contains('.')?2:0,UseLocalSetting=false};
            }
            Fits(cell,s);
            page.Components.Add(cell);
        }
        string caption=spec.kind switch {"month"=>"Месячный отчёт","day"=>"Суточный отчёт",_=>"Сменный отчёт"};
        string date(string s)=>DateTime.ParseExact(s,"yyyy-MM-ddTHH:mm:ss",CultureInfo.InvariantCulture).ToString("dd.MM.yyyy HH:mm");
        string measure=spec.metric switch {"mean"=>"Среднее","sum"=>"Сумма",_=>"Прирост"};
        var label=spec.title+(spec.unit==""?"":" ("+spec.unit+")");
        Cell("  "+caption,0,0,19,.85,12,blue,true,Color.White,true);
        Cell("  "+label,0,.85,19,1,13,light,true,null,true);
        Cell("  "+date(spec.start)+"   —   "+date(spec.end)+"     "+input.zone+"     Конец периода исключён",0,1.85,19,.7,9,Color.White,false,null,true);
        Cell("  "+input.origin,0,2.55,19,.65,9,Color.White,false,null,true);
        var data=input.trend;
        if(data.Any(v=>v.HasValue)){
            using var bitmap=new Bitmap(1320,280);
            using(var g=Graphics.FromImage(bitmap)){
                g.SmoothingMode=System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
                g.Clear(Color.White);
                double low=data.Min().Value,high=data.Max().Value;
                if(high==low){low-=1;high+=1;}
                using var pen=new Pen(accent,4);
                using var rule=new Pen(Color.FromArgb(216,227,232),2);
                using var ink=new SolidBrush(blue);
                using var font=new Font("Arial",15);
                for(int i=0;i<=4;i++){
                    float y=20+56*i;
                    g.DrawLine(rule,160,y,1305,y);
                    g.DrawString((high-(high-low)*i/4).ToString("G6"),font,ink,1,y-12);
                }
                PointF? prev=null;
                for(int i=0;i<data.Length;i++){
                    if(!data[i].HasValue){prev=null;continue;}
                    var pt=new PointF(160+1145f*i/Math.Max(1,data.Length-1),(float)(20+224*(high-data[i].Value)/(high-low)));
                    if(prev.HasValue)g.DrawLine(pen,prev.Value,pt);
                    g.FillEllipse(ink,pt.X-4,pt.Y-4,8,8);
                    prev=pt;
                }
                g.DrawString(input.note,font,ink,160,251);
            }
            page.Components.Add(new StiImage(){Name="Trace",Left=0,Top=3.2,Width=19,Height=4.0,Stretch=true,Image=(Image)bitmap.Clone()});
        }else Cell("Нет достоверных отсчётов",0,3.2,19,4,12,light);
        double[] edges={0,2.5,4.5,6.7,9.6,12.5,15.5,19};
        const double top=7.35,step=.53;
        string[] heads={spec.kind=="month"?"День":"Час","Принято","Отбрак.","Минимум","Максимум",spec.metric=="mean"?"Сумма":"Среднее",measure};
        for(int i=0;i<7;i++)Cell(heads[i],edges[i],top,edges[i+1]-edges[i],step,9,blue,true,Color.White);
        var rows=input.buckets.Append(input.total).ToArray();
        for(int j=0;j<rows.Length;j++){
            bool last=j==rows.Length-1;
            var row=rows[j];
            double?[] values={null,row.valid,row.rejected,row.minimum,row.maximum,spec.metric=="mean"?row.sum:row.mean,
                spec.metric=="counter"?row.counter:spec.metric=="mean"?row.mean:row.sum};
            var fill=last?Color.FromArgb(207,229,238):j%2==0?light:Color.White;
            for(int i=0;i<7;i++){
                var v=values[i];
                var s=i==0?(last?"Итог":row.time):v.HasValue?v.Value.ToString(i<=2?"0":"0.00"):"—";
                Cell(s,edges[i],top+step*(j+1),edges[i+1]-edges[i],step,9,fill,last,null,false,v);
            }
        }
        double bottom=top+step*(rows.Length+1);
        Cell("  "+input.warning,0,bottom,19,.75,9,Color.White,false,Color.FromArgb(131,71,13),true);
        Cell("  "+(spec.metric=="counter"?"Прирост по первой и последней точкам каждого интервала. При снижении итог недоступен.":
            "Среднее рассчитано по отсчётам. Пропуски не заменяются нулями."),0,bottom+.75,19,.62,8,Color.White,false,null,true);
        rep.Render(false);
        SheetGuard(rep.RenderedPages.Count==1,"Expected a single page");
        var result=new Dictionary<string,string>();
        foreach(var key in new[]{"pdf","xlsx"}){
            if(input.format!="both" && input.format!=key)continue;
            using var stream=new MemoryStream();
            rep.ExportDocument(key=="pdf"?StiExportFormat.Pdf:StiExportFormat.Excel2007,stream);
            SheetGuard(stream.Length>0 && stream.Length<=4194304,"Unexpected export size");
            result[key]=Convert.ToBase64String(stream.ToArray());
        }
        return result;
    }
}
