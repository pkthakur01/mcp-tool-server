"use strict";
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="workspace-token"]').content;
let ws = null, current = null, busy = false;
function notice(message, error=false) {
  $("notice").textContent = message;
  $("notice").className = error ? "error" : "";
}
async function api(path, options={}) {
  const headers={"X-Workspace-Token":token,...options.headers};
  if (options.body && typeof options.body === "string") headers["Content-Type"]="application/json";
  const response=await fetch(path,{...options,headers});
  let data;
  try { data=await response.json(); } catch { throw Error("Workspace request failed ("+response.status+")"); }
  if(response.status===401 && path!=="/api/login")showLogin();
  if (!response.ok) throw Error(typeof data.detail==="string"?data.detail:"Workspace request failed");
  return data;
}
function showLogin() {
  ws=null;current=null;
  $("workspace-view").hidden=true;$("login-view").hidden=false;$("logout").hidden=true;
  $("password").value="";$("result").textContent="";$("arguments").value="{}";
  $("config").textContent="";$("schema").textContent="";$("operation-list").replaceChildren();
  $("audit-events").replaceChildren();$("notice").textContent="";
}
async function loadWorkspace() {
  ws=await api("/api/workspace");
  $("login-view").hidden=true;$("workspace-view").hidden=false;$("logout").hidden=false;
  $("login-error").textContent="";
  if(ws.operations.length)openOperation(0);else repaint();
  await refreshAudit();
}
async function refreshAudit() {
  try {
    const data=await api("/api/audit");
    const rows=data.events.map(event=>{
      const row=document.createElement("tr");
      [event.time,event.action,event.outcome,event.tool??"—",event.elapsedMs==null?"—":event.elapsedMs+" ms"].forEach(value=>row.append(text("td",value)));
      return row;
    });
    $("audit-events").replaceChildren(...rows);
  }catch(e){if(ws)notice(e.message,true);}
}
$("login-form").addEventListener("submit",async e=>{
  e.preventDefault();$("login-button").disabled=true;$("login-error").textContent="";
  try{await post("/api/login",{password:$("password").value});$("password").value="";await loadWorkspace();}
  catch(e){$("login-error").textContent=e.message;}
  finally{$("password").value="";$("login-button").disabled=false;}
});
$("logout").addEventListener("click",async()=>{
  if(busy)return;
  try{await post("/api/logout",{});showLogin();}catch(e){if(ws)notice(e.message,true);}
});
$("refresh-audit").addEventListener("click",refreshAudit);
function post(path,data) { return api(path,{method:"POST",body:JSON.stringify(data)}); }
function text(tag,content,className) {
  const e=document.createElement(tag); e.textContent=content;
  if(className)e.className=className; return e;
}
function toolDefinition(op) {
  return {name:op.name,description:op.description,inputSchema:op.inputSchema,annotations:{readOnlyHint:true}};
}
function configuration() {
  if(!ws || !ws.selected.length)return null;
  const args=["-m","api_connect","--spec","/absolute/path/to/"+ws.filename,"--base-url",ws.baseUrl];
  if(ws.proxyFromEnv)args.push("--proxy-from-env");
  args.push("--allow",...ws.selected);
  return {mcpServers:{"psstack-api-connect":{command:"/absolute/path/to/python",args}}};
}
function repaint() {
  $("api-title").textContent=ws.title;
  $("api-file").textContent=ws.filename+" · OpenAPI "+ws.openapi;
  $("base-url").textContent=ws.baseUrl;
  $("credential-status").textContent=ws.credentialConfigured?"Bearer credential configured (server-side)":"No bearer credential configured";
  $("total").textContent=ws.operations.filter(o=>o.supported).length;
  $("approved").textContent=ws.selected.length;
  $("operation-count").textContent=ws.operations.length+" total";
  const query=$("search").value.toLowerCase().trim();
  const list=$("operation-list"); list.replaceChildren();
  ws.operations.forEach((op,index)=>{
    if(query && ![op.name,op.path,op.method,op.description].join(" ").toLowerCase().includes(query))return;
    const row=text("div","", "operation"+(current===index?" active":""));
    const checkbox=document.createElement("input");checkbox.type="checkbox";
    checkbox.checked=op.supported&&ws.selected.includes(op.name);
    checkbox.disabled=!op.supported||busy;
    checkbox.setAttribute("aria-label","Approve "+(op.name||op.path));
    checkbox.addEventListener("change",()=>changeSelection(checkbox.checked?[...new Set([...ws.selected,op.name])]:ws.selected.filter(n=>n!==op.name)));
    const open=text("button","","op-open");open.type="button";
    open.append(text("span",op.name||op.path,"op-name"));
    const route=text("span","","op-path");
    route.append(text("span",op.method,"method"+(op.method==="GET"?"":" other")),document.createTextNode("  "+op.path));
    open.append(route);
    if(!op.supported)open.append(text("span",op.reason,"op-reason"));
    open.addEventListener("click",()=>openOperation(index));
    row.append(checkbox,open);list.append(row);
  });
  if(!list.childElementCount)list.append(text("p","No matching operations.","empty"));
  $("logout").disabled=busy;
  $("import-button").disabled=busy;
  $("select-all").disabled=busy||!ws.operations.some(o=>o.supported);
  $("clear").disabled=busy||!ws.selected.length;
  $("config").textContent=configuration()?JSON.stringify(configuration(),null,2):"Approve one or more operations to generate a local MCP configuration.";
  $("copy-config").disabled=!configuration();
  refreshDetails();
}
function refreshDetails() {
  const op=current===null?null:ws.operations[current];
  $("detail").hidden=!op; $("empty").hidden=!!op;
  if(!op)return;
  $("method").textContent=op.method;
  $("path").textContent=op.path;
  $("tool-name").textContent=op.name||op.path;
  $("description").textContent=op.description;
  $("detail-status").textContent=!op.supported?"Unsupported":ws.selected.includes(op.name)?"Approved":"Not approved";
  $("detail-status").className="tag"+(op.supported&&ws.selected.includes(op.name)?"":" warn");
  $("schema").textContent=op.supported?JSON.stringify(toolDefinition(op),null,2):op.reason;
  $("execute").disabled=busy||!op.supported||!ws.selected.includes(op.name);
  $("fill-example").disabled=!op.supported;
  $("copy-schema").disabled=!op.supported;
}
function openOperation(index) {
  current=index;
  $("arguments").value="{}";
  $("result").textContent="Run an approved operation to see its response.";
  $("latency").textContent="";
  repaint();
}
async function changeSelection(selected) {
  if(busy)return;
  busy=true; repaint();
  try { ws=await post("/api/selection",{revision:ws.revision,selected});notice("Tool selection updated."); }
  catch(e){notice(e.message,true);}
  finally{busy=false;if(ws){repaint();await refreshAudit();}}
}
$("import-button").addEventListener("click",()=>$("file").click());
$("file").addEventListener("change",async e=>{
  const file=e.target.files[0];if(!file||busy)return;
  if(file.size>1_000_000){notice("Specification exceeds 1 MB.",true);e.target.value="";return;}
  const suffix=file.name.toLowerCase().match(/\.(json|yaml|yml)$/)?.[0];
  if(!suffix){notice("Choose a JSON or YAML specification.",true);return;}
  busy=true;if(ws)repaint();
  try{
    ws=await api("/api/import",{method:"POST",body:file,headers:{"X-Spec-Suffix":suffix,"X-Spec-Name":file.name.replace(/[^\x20-\x7e]/g,"_")}});
    current=null;$("search").value="";notice("Specification imported. Approve the operations you want to expose.");
    if(ws.operations.length)openOperation(0);
  }catch(e){notice(e.message,true);}
  finally{busy=false;e.target.value="";if(ws){repaint();await refreshAudit();}}
});
$("search").addEventListener("input",()=>ws&&repaint());
$("select-all").addEventListener("click",()=>changeSelection(ws.operations.filter(o=>o.supported).map(o=>o.name)));
$("clear").addEventListener("click",()=>changeSelection([]));
$("tab-test").addEventListener("click",()=>{ $("test-view").hidden=false;$("schema-view").hidden=true;$("tab-test").setAttribute("aria-selected","true");$("tab-schema").setAttribute("aria-selected","false");});
$("tab-schema").addEventListener("click",()=>{ $("test-view").hidden=true;$("schema-view").hidden=false;$("tab-test").setAttribute("aria-selected","false");$("tab-schema").setAttribute("aria-selected","true");});
$("fill-example").addEventListener("click",()=>{
  const schema=ws.operations[current].inputSchema, args={};
  Object.entries(schema.properties).forEach(([key,field])=>{
    if(field.examples?.length)args[key]=field.examples[0];
    else if(field.default!==undefined)args[key]=field.default;
    else if(schema.required.includes(key))args[key]=field.enum?.[0]??(field.type==="boolean"?false:field.type==="string"?"":0);
  });
  $("arguments").value=JSON.stringify(args,null,2);
});
$("execute").addEventListener("click",async()=>{
  if(busy||current===null)return;
  const index=current, op=ws.operations[index];let args;
  try{args=JSON.parse($("arguments").value);if(!args||Array.isArray(args)||typeof args!=="object")throw Error();}
  catch{notice("Arguments must be a valid JSON object.",true);return;}
  busy=true;repaint();$("result").textContent="Contacting upstream API…";$("latency").textContent="";
  try{
    const data=await post("/api/execute",{revision:ws.revision,name:op.name,arguments:args});
    if(current===index){$("result").textContent=JSON.stringify(data.result,null,2);$("latency").textContent=data.elapsedMs+" ms";}
    notice("API request completed.");
  }catch(e){if(current===index)$("result").textContent=e.message;notice(e.message,true);}
  finally{busy=false;if(ws){repaint();await refreshAudit();}}
});
async function copy(value){
  try{await navigator.clipboard.writeText(value);notice("Copied to clipboard.");}
  catch{notice("Clipboard unavailable. Select and copy the displayed JSON.",true);}
}
$("copy-schema").addEventListener("click",()=>copy($("schema").textContent));
$("copy-config").addEventListener("click",()=>copy($("config").textContent));
(async()=>{try{await loadWorkspace();}catch(e){showLogin();if(e.message!=="Sign in required")$("login-error").textContent=e.message;}})();
