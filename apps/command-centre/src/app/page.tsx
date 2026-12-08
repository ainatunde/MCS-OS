"use client";

import React, { useCallback, useEffect, useState } from "react";
import MCSLogo from "@/components/MCSLogo";

const API = process.env.NEXT_PUBLIC_API_URL || "https://os.mcsolutions.stream";
type Item = { [key: string]: any };
const VOID = "finance.invoice.void_draft.v1";
const LAGOS_DATE = new Intl.DateTimeFormat("en-NG", {
  timeZone: "Africa/Lagos", dateStyle: "medium", timeStyle: "short",
});

async function call(path: string, method = "GET", body?: object) {
  const response = await fetch(`${API}${path}`, { method, credentials: "include", headers: body ? {"Content-Type": "application/json"} : {}, body: body ? JSON.stringify(body) : undefined, cache: "no-store" });
  const data = await response.json().catch(() => ({ detail: "The server returned an unreadable response." }));
  if (!response.ok) throw new Error(`${response.status}: ${data.detail || "Request failed. Refresh and try again."}`);
  return data;
}

export default function CommandCentre() {
  const [session, setSession] = useState<Item | null>(null);
  const [checking, setChecking] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [products, setProducts] = useState<Item[]>([]);
  const [actions, setActions] = useState<Item[]>([]);
  const [directives, setDirectives] = useState<Item[]>([]);
  const [incidents, setIncidents] = useState<Item[]>([]);
  const [halts, setHalts] = useState<string[]>([]);
  const [status, setStatus] = useState<Item | null>(null);
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const [login, setLogin] = useState({ username: "", password: "" });
  const [directive, setDirective] = useState({ target_role: "cto", title: "", instructions: "" });
  const refresh = useCallback(async () => {
    const values = await Promise.all([call("/v1/products"), call("/v1/actions"), call("/v1/directives"), call("/v1/incidents"), call("/v1/halts"), call("/v1/integration-status")]);
    setProducts(values[0].products); setActions(values[1].actions); setDirectives(values[2].directives); setIncidents(values[3].incidents); setHalts(values[4].active_halts); setStatus(values[5]); setLoadedAt(new Date());
  }, []);
  useEffect(() => { let active = true; call("/v1/session").then(async value => { if(active) setSession(value); await refresh(); }).catch(() => { if(active) setSession(null); }).finally(() => { if(active) setChecking(false); }); return () => { active = false; }; }, [refresh]);
  async function mutate(work: () => Promise<any>, message: string) {
    setBusy(true); setError(""); setNotice("");
    try { await work(); await refresh(); setNotice(message); } catch(e) { setError(e instanceof Error ? e.message : "Request failed. Try again."); } finally { setBusy(false); }
  }
  const button = "rounded-lg px-4 py-2.5 font-semibold bg-orange-700 text-white hover:bg-orange-800 disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-orange-700";
  const secondary = "rounded-lg border border-stone-400 px-4 py-2.5 font-semibold hover:bg-stone-100 disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-orange-700";
  const input = "mt-2 w-full rounded-lg border border-stone-400 bg-white px-3 py-3 text-base focus:outline-orange-700";
  const openIncidents = incidents.filter(incident => incident.status === "open");
  if (checking) return <main className="mx-auto max-w-6xl p-8"><p role="status">Checking your session…</p></main>;
  return <main className="mx-auto max-w-6xl px-5 py-8 text-stone-900 sm:px-8">
    <header className="flex flex-wrap items-center justify-between gap-5 border-b border-stone-300 pb-6"><div className="flex items-center gap-4"><MCSLogo variant="mark" /><div><h1 className="text-2xl font-semibold">Company command centre</h1><p className="mt-1 text-sm text-stone-600">MCS operations · Africa/Lagos</p></div></div><nav aria-label="Company applications" className="flex flex-wrap gap-5 text-sm font-semibold"><a className="underline underline-offset-4" href="https://pulzz.stream">Pulzz</a><a className="underline underline-offset-4" href="https://erp.mcsolutions.stream/app">ERPNext</a>{session && <button disabled={busy} onClick={async () => {try {await call("/v1/session", "DELETE"); setSession(null);} catch(e) {setError(String(e));}}}>Sign out</button>}</nav></header>
    {error && <div role="alert" className="mt-6 rounded-lg border border-red-700 bg-red-50 p-4 text-red-900">{error} Your last confirmed view is retained.</div>}
    {notice && <p role="status" className="mt-6 text-green-800">{notice}</p>}
    {!session ? <section className="mx-auto mt-16 max-w-md"><h2 className="text-2xl font-semibold">Sign in with your ERPNext account</h2><p className="mt-3 leading-relaxed text-stone-600">Use your individual company account. Your permissions come from the company directory.</p><form className="mt-8 space-y-5" onSubmit={async e => {e.preventDefault(); setBusy(true); setError(""); try {const value=await call("/v1/session","POST",login); setLogin({...login,password:""}); setSession(value); await refresh();} catch(e) {setError(e instanceof Error?e.message:"Sign-in failed.");} finally {setBusy(false);}}}><label className="block font-medium">Email or ERPNext username<input className={input} autoComplete="username" required value={login.username} onChange={e=>setLogin({...login,username:e.target.value})} /></label><label className="block font-medium">Password<input className={input} type="password" autoComplete="current-password" required value={login.password} onChange={e=>setLogin({...login,password:e.target.value})} /></label><button className={button} disabled={busy} type="submit">{busy?"Signing in…":"Sign in"}</button></form><a className="mt-6 inline-block underline underline-offset-4" href="https://erp.mcsolutions.stream/login#forgot">Reset your ERPNext password</a></section> : <>
      <div className="mt-8 flex flex-wrap items-center justify-between gap-4"><div><p className="font-medium">Signed in: {session.role.replaceAll("_"," ")}</p><p className="mt-1 text-sm text-stone-600">{loadedAt?`Last refreshed ${loadedAt.toLocaleTimeString("en-NG",{timeZone:"Africa/Lagos"})} WAT`:"Waiting for confirmed server data"}</p></div><button className={secondary} disabled={busy} onClick={()=>mutate(refresh,"View refreshed.")}>Refresh</button></div>
      <section className="mt-10"><h2 className="text-xl font-semibold">Connections</h2><p className="mt-2 text-stone-600">Endpoint availability and workflow completion are reported separately.</p><div className="mt-5 divide-y divide-stone-300 border-y border-stone-300">{products.map(p=><div key={p.product_slug} className="flex flex-wrap justify-between gap-3 py-4"><span className="font-semibold">{p.product_slug==="tv-insights"?"Pulzz":"ERPNext integration"}</span><span>{p.health.status} · {p.health.details.observation}</span></div>)}</div><p className="mt-4 text-sm text-stone-600">Financial balances: {status?.financial_balance_status?.replaceAll("_"," ") || "unavailable"}. Company launch qualification: {status?.launch_qualified?"qualified":"not yet qualified"}.</p></section>
      <section className="mt-10"><h2 className="text-xl font-semibold">Emergency containment</h2><p className="mt-2 text-stone-600">Active halts: {halts.length?halts.join(", "):"none"}. A halt stops admission of new integration effects.</p><div className="mt-4 flex flex-wrap gap-3">{["founder_ceo","coo","cto"].includes(session.role) && <button className={button} disabled={busy||halts.includes("tv-insights")} onClick={()=>mutate(()=>call("/v1/halts","POST",{scope:"tv-insights",reason:"Operator containment from command centre"}),"Pulzz integration halt confirmed by server.")}>Halt Pulzz integration</button>}{session.role==="founder_ceo" && halts.map(scope=><button key={scope} className={secondary} disabled={busy} onClick={()=>mutate(()=>call(`/v1/halts/${encodeURIComponent(scope)}`,"DELETE"),"Containment lifted by principal.")}>Lift {scope} halt</button>)}</div></section>
      <section className="mt-10"><h2 className="text-xl font-semibold">Actions and ERP documents</h2>{actions.length===0?<p className="mt-4 text-stone-600">No integration actions recorded yet. New product events will appear here.</p>:<div className="mt-5 overflow-x-auto"><table className="w-full text-left text-sm"><caption className="sr-only">Persisted integration actions</caption><thead className="border-b border-stone-400"><tr>{["Action","State","ERP document","Receipt","Decision"].map(h=><th key={h} scope="col" className="px-3 py-3 font-semibold">{h}</th>)}</tr></thead><tbody>{actions.map(a=><tr key={a.action_id} className="border-b border-stone-200"><td className="max-w-xs break-words px-3 py-4">{a.action_type===VOID?"Remove the draft invoice of a voided order":a.action_type}<br/><span className="text-stone-600">{a.department_id} · {a.action_id}</span></td><td className="px-3 py-4">{a.status}{a.error&&<p className="mt-1 text-red-800">{a.error}</p>}</td><td className="px-3 py-4">{a.receipt?.provider_reference||"Awaiting provider"}{a.receipt?.document_state&&<p>{a.receipt.document_state}</p>}</td><td className="px-3 py-4">{a.callback_state}</td><td className="px-3 py-4">{a.status==="awaiting_approval"&&<div className="flex gap-2"><button className={secondary} disabled={busy} onClick={()=>mutate(()=>call(`/v1/approvals/${a.action_id}/decide`,"POST",{decision:"approve_and_send"}),"Approval recorded; execution awaits provider confirmation.")}>{a.action_type===VOID?"Approve removal":"Approve"}</button><button className={secondary} disabled={busy} onClick={()=>mutate(()=>call(`/v1/approvals/${a.action_id}/decide`,"POST",{decision:a.action_type===VOID?"revoke":"deny"}),a.action_type===VOID?"Draft invoice kept; reconcile it in ERPNext.":"Action denied.")}>{a.action_type===VOID?"Keep invoice":"Deny"}</button></div>}</td></tr>)}</tbody></table></div>}</section>
      <section className="mt-10">
        <h2 className="text-xl font-semibold">Guardian findings</h2>
        <div className="mt-4 divide-y divide-stone-300">
          {openIncidents.length === 0
            ? <p className="text-stone-600">No open findings recorded. This does not establish full launch qualification.</p>
            : openIncidents.map(incident => (
              <article className="py-4" key={incident.record_id}>
                <h3 className="font-semibold">{incident.check || incident.summary}</h3>
                <p className="mt-1 text-stone-600">{incident.remediation || incident.summary}</p>
                {incident.assignment && (
                  <p className="mt-2 text-sm text-stone-700">
                    Assigned to <span className="font-semibold">{incident.assignment.owner_role}</span>
                    {" · due "}{LAGOS_DATE.format(new Date(incident.assignment.due_at))} WAT
                    {incident.assignment.overdue && <span className="ml-2 font-semibold text-red-800">Overdue</span>}
                  </p>
                )}
                {incident.incident_id && !incident.assignment && <p className="mt-2 text-sm text-stone-700">Unassigned</p>}
                {!!incident.follow_ups?.length && (
                  <div className="mt-3">
                    <h4 className="text-sm font-semibold">Follow-ups</h4>
                    <ul className="mt-1 space-y-2">
                      {incident.follow_ups.map((followUp: Item) => (
                        <li key={followUp.idempotency_key} className="border-l-2 border-stone-300 pl-3">
                          <p className="whitespace-pre-wrap break-words">{followUp.note}</p>
                          <p className="text-xs text-stone-600">{LAGOS_DATE.format(new Date(followUp.created_at * 1000))} WAT</p>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </article>
            ))}
        </div>
      </section>
      <section className="mt-10"><h2 className="text-xl font-semibold">Executive directives</h2>{session.role==="founder_ceo"&&<form className="mt-5 grid gap-4" onSubmit={e=>{e.preventDefault(); mutate(()=>call("/v1/directives","POST",{...directive,sync_erp_task:false}),"Directive stored and assigned.");}}><label className="font-medium">Accountable executive<select className={input} value={directive.target_role} onChange={e=>setDirective({...directive,target_role:e.target.value})}>{["cto","cfo","coo","commercial","support","all"].map(role=><option key={role}>{role}</option>)}</select></label><label className="font-medium">Title<input className={input} required minLength={3} value={directive.title} onChange={e=>setDirective({...directive,title:e.target.value})}/></label><label className="font-medium">Instructions<textarea className={input} required minLength={5} rows={3} value={directive.instructions} onChange={e=>setDirective({...directive,instructions:e.target.value})}/></label><div><button className={button} disabled={busy}>Issue directive</button></div></form>}<div className="mt-6 divide-y divide-stone-300">{directives.length===0?<p className="text-stone-600">No directives recorded.</p>:directives.map(d=><article className="py-5" key={d.directive_id}><h3 className="font-semibold">{d.title}</h3><p className="mt-1 text-sm text-stone-600">{d.target_role} · {d.status}</p><p className="mt-3 max-w-prose whitespace-pre-wrap break-words">{d.instructions}</p><div className="mt-3 flex gap-3">{["issued","acknowledged"].includes(d.status)&&<button className={secondary} disabled={busy} onClick={()=>mutate(()=>call(`/v1/directives/${d.directive_id}/status`,"POST",{status:d.status==="issued"?"acknowledged":"in_progress"}),"Directive status confirmed.")}>{d.status==="issued"?"Acknowledge":"Start work"}</button>}</div></article>)}</div></section>
    </>}
  </main>;
}
