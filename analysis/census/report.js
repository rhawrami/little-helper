"use strict";

const ReportUI = (() => {
  const get = id => document.getElementById(id);
  const color = Object.freeze({
    green:"#44786c", blue:"#5d71ad", red:"#a25678", gold:"#96743b",
    purple:"#8062a3", muted:"#5a536e", axis:"#cbc2db",
  });
  const fills = ["#a7d3c0","#acbee6","#e6aebd","#eed2a4","#cbbbeb","#a9d8e0",
                 "#f2bba8","#c6d1a5","#b6c7ee","#eadcb3","#d8d3e3"];
  const dateText = new Intl.DateTimeFormat("en-US",{month:"short",year:"numeric",timeZone:"UTC"});
  const number = new Intl.NumberFormat("en-US",{maximumFractionDigits:2});
  const node = (tag,text,className) => {
    const item=document.createElement(tag);
    if(text!=null)item.textContent=text;
    if(className)item.className=className;
    return item;
  };
  const month = d => d.toISOString().slice(0,7);
  const iso = value => value instanceof Date ? value.toISOString().slice(0,10) : value;

  // Tables are stored once, compressed, and unpacked only for the report that asks for them.
  async function data() {
    const params=new URLSearchParams(location.search);
    const catalog=JSON.parse(get("catalog").textContent);
    const report=Object.hasOwn(catalog.reports,params.get("report"))?params.get("report"):Object.keys(catalog.reports)[0];
    const entries=await Promise.all(Object.entries(catalog.reports[report]).map(async([name,id])=>{
      const bytes=Uint8Array.from(atob(get(id).textContent),c=>c.charCodeAt(0));
      return [name,await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).json()];
    }));
    return {freeze:catalog.freeze,...Object.fromEntries(entries)};
  }

  // A mid-month freeze leaves the last charted month incomplete: {month, note}, else null.
  function partialMonth() {
    const freeze=new Date(JSON.parse(get("catalog").textContent).freeze+"T00:00:00Z");
    if(freeze.getUTCDate()===1)return null;
    const last=new Date(freeze-86400000);
    return {month:new Date(Date.UTC(last.getUTCFullYear(),last.getUTCMonth(),1)),
      note:"Partial month: through "+d3.utcFormat("%b %-d")(last)};
  }
  function dateEnd(id, min, max) {
    const input = get(id);
    const earliest = typeof min==="function" ? min : ()=>min;
    input.min=month(earliest());
    input.max=month(max);
    input.value=input.defaultValue=month(max);
    return () => {
      input.min=month(earliest());
      const value=input.value;
      if (value && value<input.min) input.value=input.min;
      if (value && value>input.max) input.value=input.max;
      return new Date((input.value||input.max)+"-01T00:00:00Z");
    };
  }

  function projectMatches(projects, text) {
    const query=text.trim().toLowerCase();
    if(!query)return projects;
    const exact=projects.filter(p=>p.project.toLowerCase()===query || p.name.toLowerCase()===query);
    if(exact.length)return exact;
    return projects.filter(p=>p.project.toLowerCase().includes(query) || p.name.toLowerCase().includes(query));
  }

  function search(id, options) {
    const input=get(id);
    input.removeAttribute("list");
    input.setAttribute("role","combobox");
    input.setAttribute("aria-autocomplete","list");
    input.setAttribute("aria-expanded","false");
    const wrap=node("span",null,"report-search"), list=node("span",null,"report-search-list");
    list.id=id+"-results";
    list.setAttribute("role","listbox");
    list.hidden=true;
    input.setAttribute("aria-controls",list.id);
    input.before(wrap);
    wrap.append(input,list);
    let found=[], selected=-1;
    function highlight() {
      for(const [i,item] of [...list.children].entries())item.setAttribute("aria-selected",String(i===selected));
      if(selected<0){input.removeAttribute("aria-activedescendant");return;}
      input.setAttribute("aria-activedescendant",list.children[selected].id);
      list.children[selected].scrollIntoView({block:"nearest"});
    }
    function hide() {
      list.hidden=true;
      input.setAttribute("aria-expanded","false");
      input.removeAttribute("aria-activedescendant");
      selected=-1;
    }
    function choose(project) {
      input.value=project.project;
      input.dispatchEvent(new Event("input",{bubbles:true}));
      hide();
      input.focus();
    }
    function show() {
      const q=input.value.toLowerCase().trim();
      const candidates=options();
      const rank=p=>(p.project===q||p.name.toLowerCase()===q)?0:
        (p.project.startsWith(q)||p.name.toLowerCase().startsWith(q))?1:2;
      found=candidates.filter(p=>!q||p.project.toLowerCase().includes(q)||p.name.toLowerCase().includes(q))
        .sort((a,b)=>rank(a)-rank(b)||a.name.localeCompare(b.name)).slice(0,10);
      selected=-1;
      input.removeAttribute("aria-activedescendant");
      list.replaceChildren(...found.map((project,i)=>{
        const item=node("span",null,"option");
        item.id=list.id+"-"+i;
        item.setAttribute("role","option");
        item.setAttribute("aria-selected","false");
        item.append(node("strong",project.name));
        if(project.name.toLowerCase()!==project.project)item.append(node("small",project.project));
        item.addEventListener("pointerdown",event=>event.preventDefault());
        item.addEventListener("click",()=>choose(project));
        return item;
      }));
      if(!found.length)list.append(node("span","No matching projects.","search-empty"));
      list.hidden=false;
      input.setAttribute("aria-expanded","true");
    }
    input.addEventListener("focus",show);
    input.addEventListener("input",show);
    input.addEventListener("blur",hide);
    input.addEventListener("keydown",event=>{
      if(event.key==="Escape"&&!list.hidden){event.preventDefault();hide();return;}
      if(event.key==="ArrowDown"||event.key==="ArrowUp"){
        event.preventDefault();
        if(list.hidden)show();
        if(!found.length)return;
        const step=event.key==="ArrowDown"?1:-1;
        selected=selected<0?(step===1?0:found.length-1):(selected+step+found.length)%found.length;
        highlight();
      }else if(event.key==="Enter"&&!list.hidden&&found.length){
        event.preventDefault();
        choose(found[Math.max(0,selected)]);
      }
    });
  }

  // Model releases drawn as dashed lines. config/model_releases.csv says how they were chosen.
  const tierColor={closed:color.purple,open:color.gold,both:color.muted};
  const companies=["OpenAI","Anthropic","Google","xAI","DeepSeek","Moonshot","Z.ai"];
  let releaseList=null, logoPaths=null;
  const logos=()=>logoPaths??=JSON.parse(get("catalog").textContent).logos||{};
  const releases=()=>releaseList??=(JSON.parse(get("catalog").textContent).releases||[])
    .map(r=>({...r,at:new Date(r.date+"T00:00:00Z")}));
  const hiddenCompanies=()=>new Set((get("hidden-companies")?.value||"").split(",").filter(c=>companies.includes(c)));
  function listedReleases() {
    const choice=get("model-releases")?.value;
    if(!choice||choice==="off")return [];
    if(choice==="best")return releases();
    if(choice==="frontier")return releases().filter(r=>r.frontier);
    if(choice==="closed"||choice==="open")return releases().filter(r=>r.frontier&&r.weights===choice);
    return releases().filter(r=>r.company===choice);
  }
  function chosenReleases() {
    if(companies.includes(get("model-releases")?.value))return listedReleases();
    const hidden=hiddenCompanies();
    return listedReleases().filter(r=>!hidden.has(r.company));
  }
  function logo(company, size) {
    const svg=d3.create("svg").attr("viewBox","0 0 24 24").attr("width",size).attr("height",size).attr("aria-hidden","true").attr("class","company-logo");
    svg.append("path").attr("d",logos()[company]).attr("fill","currentColor").attr("fill-rule","evenodd");
    return svg.node();
  }
  // Each point covers a whole month or quarter, so a line sits on the period that contains the release.
  const period=(date,unit)=>(unit==="quarter"?d3.utcMonth.every(3):d3.utcMonth).floor(date);
  function releaseMarks(from, to, unit="month") {
    const seen=new Map();
    for(const r of chosenReleases()){
      const x=period(r.at,unit);
      if(x<from||x>to)continue;
      const other=seen.get(+x);
      seen.set(+x,{x,weights:other&&other.weights!==r.weights?"both":r.weights});
    }
    const marks=seen.size?[Plot.ruleX([...seen.values()],{x:"x",stroke:r=>tierColor[r.weights],strokeWidth:1.1,strokeDasharray:"4 4",
      strokeOpacity:.6,className:"model-releases"})]:[];
    const partial=unit==="month"?partialMonth():null;
    if(partial&&partial.month>=from&&partial.month<=to)
      marks.push(Plot.ruleX([partial.month],{stroke:"#8a8f98",strokeWidth:9,strokeOpacity:.18}));
    return marks;
  }
  function releaseNote(date, unit="month") {
    const found=chosenReleases().filter(r=>+period(r.at,unit)===+period(date,unit));
    const partial=unit==="month"?partialMonth():null;
    return (partial&&+partial.month===+period(date,unit)?"\n"+partial.note:"")
      +(found.length?"\nReleased: "+found.map(r=>r.model).join("\nReleased: "):"");
  }
  // Names go above the lines, upright, wherever neighboring lines leave room. A period with several releases
  // names its highest-scoring model and counts the rest, or names more of them if there is space.
  const nameStep=9.5, lineGap=7, logoSize=9;
  const shortName=model=>model.replace(/ \([^)]*\)$/,"");
  let ruler=null;
  function nameWidth(text) {
    ruler??=document.createElement("canvas").getContext("2d");
    ruler.font="10px "+getComputedStyle(document.body).fontFamily;
    return ruler.measureText(text).width;
  }
  function placeNames(plot, width, unit) {
    const scale=plot.scale("x"), [from,to]=scale.domain;
    const groups=d3.groups(chosenReleases().filter(r=>{const x=period(r.at,unit);return x>=from&&x<=to;}),r=>+period(r.at,unit))
      .map(([key,rows])=>({x:scale.apply(new Date(key)),rows:rows.toSorted((a,b)=>b.eci-a.eci),shown:0})).sort((a,b)=>b.x-a.x);
    const clear=groups.filter((g,i)=>[groups[i-1],groups[i+1]].every(other=>!other||Math.abs(other.x-g.x)>=lineGap));
    const half=g=>g.shown*nameStep/2;
    const fits=g=>g.x+half(g)<=width&&clear.every(other=>other===g||!other.shown||Math.abs(other.x-g.x)>=half(g)+half(other));
    for(const g of clear){g.shown=1;if(!fits(g))g.shown=0;}
    for(const g of clear)while(g.shown&&g.shown<g.rows.length){g.shown++;if(!fits(g)){g.shown--;break;}}
    const names=clear.flatMap(g=>g.rows.slice(0,g.shown).map((r,i)=>({company:r.company,model:r.model,date:r.date,
      x:g.x-half(g)+(i+.5)*nameStep,
      text:shortName(r.model)+(i===g.shown-1&&g.shown<g.rows.length?" +"+(g.rows.length-g.shown):"")})));
    return names;
  }
  function timePlot(options, unit="month") {
    const plot=Plot.plot(options);
    if(!chosenReleases().length)return plot;
    const names=placeNames(plot,options.width,unit);
    if(!names.length)return plot;
    const lane=Math.ceil(d3.max(names,d=>nameWidth(d.text)))+logoSize+10;
    const taller=Plot.plot({...options,height:options.height+lane-14,marginTop:lane+6});
    const item=d3.select(taller).append("g").attr("class","release-names").selectAll("g").data(names).join("g")
      .attr("transform",d=>`translate(${d.x},${lane+3})`);
    item.append("title").text(d=>d.company+" · "+d.model+" · "+d.date);
    item.append("path").attr("d",d=>logos()[d.company]).attr("fill-rule","evenodd")
      .attr("transform",`translate(${-logoSize/2},${-logoSize}) scale(${logoSize/24})`);
    item.append("text").attr("text-anchor","start").attr("transform","rotate(-90)").attr("x",logoSize+3).attr("dy","0.33em").text(d=>d.text);
    return taller;
  }
  let syncCompanies=()=>{};
  function releaseControl(host) {
    if(!releases().length||!get("filters")?.contains(host))return;
    const label=node("label","Model releases"), select=node("select");
    select.id="model-releases";
    for(const [value,text] of [["frontier","Frontier models"],["closed","Frontier, closed weights"],["open","Frontier, open weights"],
      ["best","Each company's best so far"],...companies.map(c=>[c,"Only "+c+": best so far"]),["off","Hide"]])
      select.add(new Option(text,value));
    label.append(select);
    (get("reset-filters")||host).before(label);
    const hidden=node("input"), toggles=node("div",null,"report-legend company-toggles");
    hidden.type="hidden";
    hidden.id="hidden-companies";
    toggles.setAttribute("role","group");
    toggles.setAttribute("aria-label","Companies shown in model releases");
    toggles.append(node("span","Companies shown"),...companies.map(company=>{
      const button=node("button");
      button.type="button";
      button.dataset.company=company;
      button.append(logo(company,12),company);
      button.addEventListener("click",()=>{
        const off=hiddenCompanies();
        if(!off.delete(company))off.add(company);
        hidden.value=companies.filter(c=>off.has(c)).join(",");
        for(const type of ["input","change"])hidden.dispatchEvent(new Event(type,{bubbles:true}));
      });
      return button;
    }));
    get("filters").append(hidden,toggles);
    syncCompanies=()=>{
      const off=hiddenCompanies(), listed=new Set(listedReleases().map(r=>r.company));
      toggles.hidden=select.value==="off"||companies.includes(select.value);
      for(const button of toggles.querySelectorAll("button")){
        const none=!listed.has(button.dataset.company);
        button.disabled=none;
        button.title=none?"No releases under this choice":"";
        button.setAttribute("aria-pressed",String(none||!off.has(button.dataset.company)));
      }
    };
    const details=node("details",null,"report-data release-list"), body=node("div");
    details.append(node("summary","Which models are the dashed lines?"),body);
    get("filters").append(details);
    details.addEventListener("toggle",()=>{if(details.open)fill();});
    for(const input of [select,hidden])input.addEventListener("change",()=>{syncCompanies();if(details.open)fill();});
    function fill() {
      const rule=node("p","Frontier means the model had the highest score on the Epoch Capabilities Index among models with the same kind of weights, "+
        "open or closed, when it was released. All companies compete, but only these seven are drawn, and hiding one does not promote another. "+
        "The best-so-far choices show each release that was its company's best so far among its own open or closed models. "+
        "Scores are Epoch's estimates as of December 22, 2026, and dates are Epoch's. Lines sit on the month or quarter of release. "+
        "Purple is closed weights, gold is open, and gray is both in the same period. "+
        "Names appear where there is room, and pointing at a line chart shows every release in that period. "+
        "A solid line, where a chart has one, marks December 2022 or a project's change of workflow. "+
        "The lines show timing, not that a model caused a change. ");
      const source=node("a","Epoch AI, CC BY 4.0");
      source.href="https://epoch.ai/eci";
      rule.append(source);
      const table=node("table"), head=table.createTHead().insertRow();
      for(const text of ["Released","Company","Model","Weights","Index"]){const th=node("th",text);th.scope="col";head.append(th);}
      const rows=table.createTBody();
      for(const r of chosenReleases().toReversed()){
        const tr=rows.insertRow();
        tr.insertCell().textContent=r.date;
        tr.insertCell().append(logo(r.company,12),r.company);
        tr.insertCell().textContent=r.model;
        const cell=tr.insertCell(), mark=node("i",null,"legend-mark");
        mark.style.background=tierColor[r.weights];
        cell.append(mark,r.weights);
        tr.insertCell().textContent=r.eci;
      }
      const frame=node("div",null,"table-scroll");
      frame.append(table);
      body.replaceChildren(rule,frame);
    }
  }

  function bindView(fields, host) {
    releaseControl(host);
    if(get("model-releases"))fields={...fields,models:"model-releases",hide:"hidden-companies"};
    const entries=Object.entries(fields).map(([key,id])=>[key,get(id)]);
    const defaults=new Map(entries.map(([key,input])=>[key,input.value]));
    const params=new URLSearchParams(location.search);
    for(const [key,input] of entries){
      if(!params.has(key))continue;
      let value=params.get(key);
      if(input instanceof HTMLSelectElement && ![...input.options].some(option=>option.value===value))continue;
      if(input.type==="month" && !/^\d{4}-\d{2}$/.test(value))continue;
      input.value=value;
    }
    const target=node("span",null,"report-tools");
    const button=node("button","Copy view link");
    const status=node("span");
    status.setAttribute("role","status");
    const fallback=node("input");
    fallback.readOnly=true;
    fallback.hidden=true;
    fallback.setAttribute("aria-label","View link");
    button.type="button";
    target.append(button,status,fallback);
    host.append(target);
    function address() {
      const url=new URL(location.href);
      for(const [key,input] of entries){
        url.searchParams.delete(key);
        if(input.value!==defaults.get(key))url.searchParams.set(key,input.value);
      }
      return url;
    }
    function sync() {
      syncCompanies();
      const selected=entries.find(([key])=>key==="project")?.[1].value.trim();
      const cohort=entries.find(([key])=>key==="cohort")?.[1].value;
      for(const link of document.querySelectorAll(".report-bar nav a")){
        const url=new URL(link.getAttribute("href"), location.href);
        if(selected){
          url.searchParams.set("project",selected);
          if(cohort==="all"||cohort==="fixed")url.searchParams.set("cohort",cohort);
        }else{
          url.searchParams.delete("project");
          url.searchParams.delete("cohort");
        }
        link.href=url.href;
      }
      try{ history.replaceState(null,"",address()); }catch{ /* The copy control can still build an offline URL. */ }
    }
    button.addEventListener("click",async()=>{
      const url=address().href;
      try{
        await navigator.clipboard.writeText(url);
        fallback.hidden=true;
        status.textContent="View link copied";
      }catch{
        fallback.hidden=false;
        fallback.value=url;
        fallback.select();
        status.textContent="Copy the selected link";
      }
    });
    for(const [,input] of entries)input.addEventListener("change",sync);
    sync();
    sync.reset=()=>{
      for(const [key,input] of entries)input.value=defaults.get(key);
      toggles.clear();
      sync();
    };
    return sync;
  }

  const toggles=new Map();
  function filterSeries(chart,series,redraw,legendId=chart.replace(/-chart$/, "")+"-legend") {
    const legend=get(legendId);
    if(!legend)return series;
    const off=toggles.get(chart)||new Set();
    toggles.set(chart,off);
    if(series.every(s=>off.has(s.key))&&series.length)off.delete(series[0].key);
    const focused=legend.contains(document.activeElement)?document.activeElement.dataset.series:null;
    legend.classList.add("report-legend");
    legend.replaceChildren(...series.map(s=>{
      const button=node("button"), mark=node("i",null,"legend-mark");
      mark.style.background=s.color;
      button.type="button";
      button.dataset.series=s.key;
      button.setAttribute("aria-pressed",String(!off.has(s.key)));
      button.disabled=series.length===1;
      button.append(mark,s.label);
      button.addEventListener("click",()=>{
        if(off.has(s.key))off.delete(s.key);
        else if(series.filter(a=>!off.has(a.key)).length>1)off.add(s.key);
        redraw();
      });
      return button;
    }));
    if(focused)[...legend.children].find(button=>button.dataset.series===focused)?.focus({preventScroll:true});
    return series.filter(s=>!off.has(s.key));
  }

  function download(filename, rows, keys) {
    const sanitize=value=>{
      const v=iso(value);
      return typeof v==="string"&&/^[=+\-@\t\r\n]/.test(v)?"'"+v:v;
    };
    const csv=d3.csvFormat(rows.map(row=>Object.fromEntries(keys.map(key=>[key,sanitize(row[key])]))),keys);
    const url=URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8"}));
    const link=node("a");
    link.href=url;
    link.download=filename;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }

  function pager(host, count, size, page, select) {
    const last=Math.max(0,Math.ceil(count/size)-1);
    const first=page*size+1;
    const previous=node("button","Previous"), next=node("button","Next");
    previous.type=next.type="button";
    previous.disabled=page===0;
    next.disabled=page>=last;
    previous.addEventListener("click",()=>select(page-1));
    next.addEventListener("click",()=>select(page+1));
    const status=node("span",count?number.format(first)+"–"+number.format(Math.min(count,first+size-1))+" of "+number.format(count):"0 rows");
    status.setAttribute("role","status");
    host.classList.add("report-pager");
    host.replaceChildren(status,previous,next);
  }

  function chartValues(id, rows, columns) {
    const chart=get(id);
    if (!chart) return;
    let details=get(id+"-values");
    if(!details){
      details=node("details",null,"report-data");
      details.id=id+"-values";
      details.append(node("summary","Chart data"));
      chart.after(details);
    }
    details.hidden=!rows.length;
    if(!rows.length)return;
    const frame=node("div",null,"table-scroll"), table=node("table"), body=table.createTBody();
    const headings=table.createTHead().insertRow();
    for(const col of columns){
      const th=node("th",col.label);
      th.scope="col";
      headings.append(th);
    }
    frame.append(table);
    const controls=node("div",null,"report-pager"), nav=node("span"), csv=node("button","Download chart CSV");
    csv.type="button";
    const csvRows=()=>rows.map(row=>Object.fromEntries(columns.map(col=>[col.label,col.get(row)])));
    csv.addEventListener("click",()=>download("little-helper-"+id+".csv",csvRows(),columns.map(col=>col.label)));
    controls.append(nav,csv);
    let page=0;
    const size=12;
    function fill(next){
      page=next;
      body.replaceChildren(...rows.slice(page*size,(page+1)*size).map(row=>{
        const tr=node("tr");
        for(const col of columns){
          const value=col.get(row);
          tr.append(node("td",value==null?"—":col.format?col.format(value):
            value instanceof Date?dateText.format(value):typeof value==="number"?number.format(value):String(value)));
        }
        return tr;
      }));
      pager(nav,rows.length,size,page,fill);
    }
    details.replaceChildren(details.querySelector("summary"),controls,frame);
    details.ontoggle=()=>{if(details.open)fill(page);};
    if(details.open)fill(0);
  }

  function timeValues(id,rows,series,periodKey="date",percent=false) {
    const columns=[{label:"Period",get:r=>r[periodKey]},...series.map(s=>({
      label:s.label+(percent?" (%)":""),get:r=>r[s.key]==null?null:r[s.key]*(percent?100:1),
    }))];
    chartValues(id,rows.filter(row=>series.some(s=>Number.isFinite(row[s.key]))),columns);
  }

  return {color,fills,data,month,partialMonth,dateEnd,projectMatches,search,bindView,releaseMarks,releaseNote,timePlot,filterSeries,download,pager,chartValues,timeValues};
})();
