function save(name: string, content: string, type: string) {
  const url=URL.createObjectURL(new Blob([content],{type}));
  const a=document.createElement('a');a.href=url;a.download=name;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
export function downloadJSON(name:string,value:unknown){save(name,JSON.stringify(value,null,2),'application/json');}
export function downloadCSV(name:string,rows:object[]){
  if(!rows.length)return;
  const keys=Object.keys(rows[0]);
  const quote=(v:unknown)=>{let str=String(v??'');if(/^[=+@\-\t\r]/.test(str))str="'"+str;return '"'+str.replace(/"/g,'""')+'"';};
  save(name,[keys,...rows.map(r=>keys.map(k=>(r as Record<string,unknown>)[k]))].map(row=>row.map(quote).join(',')).join('\r\n'),'text/csv;charset=utf-8');
}
