import { lazy, Suspense, useEffect, useState } from 'react';
import LandingPage from './LandingPage';
import { Logo } from './components/Uilora';
const Workspace = lazy(() => import('./App'));
export default function Root() {
  const [analysis, setAnalysis] = useState((location.hash.startsWith('#analysis') || location.hash === '#inspector-panel'));
  useEffect(() => { const route = () => { setAnalysis((location.hash.startsWith('#analysis') || location.hash === '#inspector-panel')); if (!location.hash || location.hash === '#home' || location.hash === '#analysis') window.scrollTo(0, 0); else requestAnimationFrame(()=>document.getElementById(location.hash.slice(1))?.scrollIntoView()); }; window.addEventListener('hashchange', route); return () => window.removeEventListener('hashchange', route); }, []);
  return analysis ? <Suspense fallback={<div className="app-loading"><Logo/><h1>Opening the forest atlas</h1><p>Preparing your analysis workspace…</p></div>}><Workspace /></Suspense> : <LandingPage onOpenExplorer={() => { location.hash = 'analysis'; }} />;
}
