import { useEffect, useState, type ButtonHTMLAttributes, type HTMLAttributes, type InputHTMLAttributes } from 'react';

// Adapted from Uilora's official AppleGlassNav, Utility Buttons and GlassForm.
// Source URLs and adaptations are recorded in UI-SOURCES.md. CSS transitions
// replace Framer Motion so these components do not add a runtime dependency.
export function AppleGlassNav({items,className='',activeTab}:{items:{name:string;href:string}[];className?:string;activeTab?:string}) {
  const [active,setActive]=useState(activeTab || items[0]?.name);
  useEffect(()=>{if(activeTab)setActive(activeTab)},[activeTab]);
  return <nav aria-label="Main navigation" className={`apple-glass-nav ${className}`}>{items.map(item=><a key={item.name} href={item.href} onClick={()=>setActive(item.name)} aria-current={active===item.name?'page':undefined} className={active===item.name?'nav-active':''}>{active===item.name&&<span className="glass-active" aria-hidden="true"/>}<span className="nav-label">{item.name}</span></a>)}</nav>;
}
export function UtilityButton({children,className='',type='button',...props}:ButtonHTMLAttributes<HTMLButtonElement>){
 return <button type={type} className={`uilora-button ${className}`} {...props}><span className="button-glow" aria-hidden="true"/><span className="button-content">{children}</span></button>;
}
export function GlassPanel({children,className='',...props}:HTMLAttributes<HTMLDivElement>){
 return <div className={`glass-panel ${className}`} {...props}>{children}</div>;
}
export function GlassInput({className='',...props}:InputHTMLAttributes<HTMLInputElement>){return <input className={`glass-input ${className}`} {...props}/>;}
// A short, finite reveal; the accessible name stays stable throughout.
export function Brand(){
 const [label,setLabel]=useState('canopy');
 useEffect(()=>{
  const motion=window.matchMedia('(prefers-reduced-motion: reduce)');
  if(motion.matches)return;
  const word='canopy', glyphs='abcdefghijklmnopqrstuvwxyz';
  let frame=0;
  const timer=window.setInterval(()=>{
   frame++;
   const resolved=Math.floor(frame/2);
   setLabel(word.split('').map((letter,index)=>index<resolved?letter:glyphs[(frame*7+index*11)%glyphs.length]).join(''));
   if(resolved>=word.length)window.clearInterval(timer);
  },150);
  const stop=()=>{if(motion.matches){window.clearInterval(timer);setLabel(word);}};
  motion.addEventListener('change',stop);
  return()=>{window.clearInterval(timer);motion.removeEventListener('change',stop);};
 },[]);
 return <a className="canopy-brand" href="#home" aria-label="canopy. home"><Logo/><span className="canopy-wordmark" aria-hidden="true">{label}<span className="brand-period">.</span></span></a>;
}
export function ActionArrow(){return <span className="arrow-disc" aria-hidden="true"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M7 17 17 7M7 7h10v10"/></svg></span>;}

export function Logo(){return <span className="canopy-logo" aria-hidden="true"><img src="/canopy-logo-transparent.png" alt="" width="36" height="36" decoding="async"/></span>;}
