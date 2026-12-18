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

  function bindView(fields, host) {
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

  return {color,fills,month,dateEnd,projectMatches,search,bindView,filterSeries,download,pager,chartValues,timeValues};
})();
