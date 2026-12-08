"""Narrow, private browser console for the Guardian Dot principal."""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from services.control.security import (
    GUARDIAN_DOT_COOKIE,
    GUARDIAN_DOT_SESSION_SECONDS,
    create_guardian_dot_session,
    guardian_dot_origin,
    revoke_guardian_dot_session,
)

router = APIRouter()


class DotLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=32, max_length=4096)


@router.get("/v1/guardian-incidents/console", response_class=HTMLResponse)
async def guardian_dot_console():
    nonce = secrets.token_urlsafe(18)
    # Inline JavaScript is nonce-bound; all incident content is rendered with textContent.
    page = _PAGE.replace("__SCRIPT_NONCE__", nonce)
    response = HTMLResponse(page, headers={
        "Cache-Control": "no-store, private",
        "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    })
    return response


@router.post("/v1/guardian-incidents/console/session")
async def guardian_dot_login(payload: DotLogin, request: Request, response: Response):
    guardian_dot_origin(request)
    sid = create_guardian_dot_session(request, payload.token)
    response.set_cookie(
        GUARDIAN_DOT_COOKIE,
        sid,
        max_age=GUARDIAN_DOT_SESSION_SECONDS,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/v1/guardian-incidents",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"status": "signed_in", "expires_in": GUARDIAN_DOT_SESSION_SECONDS}


@router.delete("/v1/guardian-incidents/console/session")
async def guardian_dot_logout(request: Request, response: Response):
    guardian_dot_origin(request)
    revoke_guardian_dot_session(request, request.cookies.get(GUARDIAN_DOT_COOKIE))
    response.delete_cookie(GUARDIAN_DOT_COOKIE, path="/v1/guardian-incidents", secure=True, httponly=True, samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return {"status": "signed_out"}


_PAGE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Guardian incidents | MCS-OS</title>
<style>
  :root {
    font: 16px/1.5 system-ui, sans-serif;
    color: #201d19;
    background: #faf9f6;
  }
  body { margin: 0; }
  main { max-width: 58rem; margin: auto; padding: 2rem 1rem; }
  h1 { font-size: 1.7rem; }
  h2 { font-size: 1.2rem; }
  p, small, .muted { color: #625d55; }
  .card {
    background: white;
    border: 1px solid #ded9d0;
    border-radius: 12px;
    padding: 1rem;
    margin: 1rem 0;
  }
  label { display: block; font-weight: 600; margin: .75rem 0; }
  input, select, textarea {
    box-sizing: border-box;
    display: block;
    width: 100%;
    padding: .65rem;
    border: 1px solid #aaa398;
    border-radius: 7px;
    font: inherit;
    margin-top: .25rem;
  }
  button {
    border: 0;
    border-radius: 7px;
    background: #a34212;
    color: white;
    padding: .65rem 1rem;
    font: inherit;
    font-weight: 650;
    cursor: pointer;
  }
  button.secondary { background: #eeeae4; color: #201d19; }
  form { max-width: 40rem; }
  .error { color: #8b1515; }
  .ok { color: #176b38; }
  .row { display: flex; gap: .6rem; align-items: center; flex-wrap: wrap; }
  .meta { font-size: .9rem; overflow-wrap: anywhere; }
  .hidden { display: none; }
  .followup {
    border-left: 3px solid #e5dfd5;
    padding: .25rem .75rem;
    margin: .5rem 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
</style>
</head>
<body>
<main>
  <header><h1>Guardian incidents</h1></header>
  <p id="message" role="status" aria-live="polite"></p>
  <section id="login" class="card">
    <h2>Sign in</h2>
    <form id="login-form">
      <label>Guardian token
        <input id="token" type="password" autocomplete="off" required minlength="32" maxlength="4096">
      </label>
      <button>Sign in</button>
    </form>
  </section>
  <section id="workspace" class="hidden">
    <div class="row">
      <button id="refresh" class="secondary">Refresh incidents</button>
      <button id="logout" class="secondary">Sign out</button>
      <span id="loaded" class="meta muted"></span>
    </div>
    <div id="incidents" aria-live="polite"></div>
  </section>
</main><script nonce="__SCRIPT_NONCE__">
(()=>{
 'use strict';
 const $=id=>document.getElementById(id);
 const base='/v1/guardian-incidents';
 let busy=false;
 function status(text,kind=''){const message=$('message');message.textContent=text;message.className=kind;}
 async function req(path,options={}){
  const response=await fetch(path,{...options,credentials:'same-origin',cache:'no-store',headers:{...(options.body?{'Content-Type':'application/json'}:{}),...(options.headers||{})}});
  const data=await response.json().catch(()=>({detail:'Unexpected server response'}));
  if(!response.ok){const error=new Error(data.detail||`Request failed (${response.status})`);error.status=response.status;throw error;}
  return data;
 }
 function el(tag,text,cls){const node=document.createElement(tag);if(text!==undefined)node.textContent=String(text);if(cls)node.className=cls;return node;}
 function formButton(text){const button=el('button',text);button.type='submit';return button;}
 function safeDate(value){
  if(!value)return '—';
  const input=typeof value==='number'&&value<100000000000?value*1000:value;
  const date=new Date(input);
  return Number.isNaN(date.valueOf())?String(value):date.toLocaleString('en-NG',{timeZone:'Africa/Lagos',dateStyle:'medium',timeStyle:'short'})+' WAT';
 }
 async function load(){
  try{
   const data=await req(base);
   render(data);
   $('login').classList.add('hidden');
   $('workspace').classList.remove('hidden');
  }catch(error){
   if(error.status===401){$('workspace').classList.add('hidden');$('login').classList.remove('hidden');}
   throw error;
  }
 }
 async function act(work,success,afterRefresh){
  if(busy)return false;
  busy=true;status('Working…');
  try{
   await work();
   await load();
   if(afterRefresh)afterRefresh();
   status(success,'ok');
   return true;
  }catch(error){status(error instanceof Error?error.message:'Request failed.','error');return false;}
  finally{busy=false;}
 }
 function render(data){
  const root=$('incidents');root.replaceChildren();
  const rows=Array.isArray(data.incidents)?data.incidents:[];
  if(!rows.length){root.append(el('p','No Guardian incidents are available.'));return;}
  for(const incident of rows){
   const card=el('article',undefined,'card');
   card.append(el('h2',incident.check||incident.incident_id));
   card.append(el('p',incident.incident_id,'meta'));
   card.append(el('p',`${incident.severity||'Unknown severity'} · ${incident.status||'Unknown status'} · detected ${safeDate(incident.detected_at)}`,'meta'));
   if(incident.resolved_at)card.append(el('p','Guardian verified recovery at '+safeDate(incident.resolved_at),'meta'));
   if(incident.remediation&&incident.status==='open')card.append(el('p',incident.remediation));
   const assignment=incident.assignment;
   card.append(el('p',assignment?`Assigned to ${assignment.owner_role}; due ${safeDate(assignment.due_at)}`:'Unassigned','meta'));
   if(assignment?.overdue)card.append(el('p','Overdue','error'));
   if(incident.status==='open'&&!assignment){
    const form=document.createElement('form');form.append(el('h3','Assign incident'));
    const roleLabel=el('label','Owner role');const role=document.createElement('select');
    for(const name of ['cto','cfo','coo','commercial','support']){const option=el('option',name);option.value=name;role.append(option);}
    roleLabel.append(role);form.append(roleLabel);
    const dueLabel=el('label','Due date and time (Africa/Lagos, WAT +01:00)');
    const due=document.createElement('input');due.type='datetime-local';due.required=true;dueLabel.append(due);form.append(dueLabel);
    form.append(formButton('Save assignment'));
    form.addEventListener('submit',event=>{
     event.preventDefault();
     if(!due.value){status('Choose a due date and time.','error');return;}
     const iso=due.value+':00+01:00';
     void act(()=>req(`${base}/${encodeURIComponent(incident.incident_id)}/assign`,{method:'POST',body:JSON.stringify({owner_role:role.value,due_at:iso})}),'Assignment saved.');
    });
    card.append(form);
   }
   if(assignment){
    const form=document.createElement('form');form.append(el('h3','Record follow-up'));
    const noteLabel=el('label','Note');const note=document.createElement('textarea');note.required=true;note.minLength=2;note.maxLength=2048;note.rows=3;noteLabel.append(note);form.append(noteLabel);
    form.append(formButton('Add follow-up'));
    let pendingNote=null;let pendingKey=null;
    form.addEventListener('submit',event=>{
     event.preventDefault();const value=note.value.trim();
     if(value.length<2){status('Add a follow-up note.','error');return;}
     if(value!==pendingNote){pendingNote=value;pendingKey=crypto.randomUUID();}
     const key=pendingKey;
     void act(()=>req(`${base}/${encodeURIComponent(incident.incident_id)}/follow-ups`,{method:'POST',body:JSON.stringify({note:value,idempotency_key:key})}),'Follow-up recorded.',()=>{pendingNote=null;pendingKey=null;note.value='';});
    });
    card.append(form);
   }
   if(Array.isArray(incident.follow_ups)&&incident.follow_ups.length){
    card.append(el('h3','Follow-ups'));
    for(const followUp of incident.follow_ups){
     const item=el('div',undefined,'followup');item.append(el('div',followUp.note));item.append(el('small',safeDate(followUp.created_at)));card.append(item);
    }
   }
   root.append(card);
  }
  $('loaded').textContent=`Loaded ${new Date().toLocaleTimeString('en-NG',{timeZone:'Africa/Lagos'})} WAT`;
 }
 $('login-form').addEventListener('submit',event=>{
  event.preventDefault();
  void act(async()=>{const token=$('token').value;try{await req(`${base}/console/session`,{method:'POST',body:JSON.stringify({token})});}finally{$('token').value='';}},'Signed in.');
 });
 $('refresh').addEventListener('click',()=>act(()=>Promise.resolve(),'Incidents refreshed.'));
 $('logout').addEventListener('click',()=>{
  void act(async()=>{await req(`${base}/console/session`,{method:'DELETE'});$('workspace').classList.add('hidden');$('login').classList.remove('hidden');},'Signed out.');
 });
 load().catch(()=>{});
})();
</script></body></html>'''
