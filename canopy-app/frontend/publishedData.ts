declare global { interface Window { CANOPY_PUBLISHED?: Record<string,unknown>; } }
export async function readPublishedData(name:string):Promise<any> {
  if(window.CANOPY_PUBLISHED?.[name]) return window.CANOPY_PUBLISHED[name];
  const res=await fetch(`/data/${name}.json`);
  if(!res.ok)throw new Error('Published dataset unavailable');
  return res.json();
}
