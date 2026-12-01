(function(){
"use strict";
const $ = (id) => document.getElementById(id);
const fmt = new Intl.NumberFormat("pt-BR");
const fmt1 = new Intl.NumberFormat("pt-BR",{maximumFractionDigits:1});
// Descrição do canal para os pedidos ao Claude (o painel atende vários canais: nada de tema fixo)
function canalTexto(){ const c = S.data && S.data.canal && S.data.canal.rows; const nome = c && !Array.isArray(c) && c.canal ? "“" + c.canal + "” " : ""; return "Canal brasileiro " + nome + "(deduza o tema pelos títulos dos vídeos)."; }
// Duração legível: 45s, 12:08, 1:02:05
const fmtDur = (s) => { s = Math.round(Number(s) || 0); if (s < 60) return s + "s"; const h = Math.floor(s/3600), m = Math.floor(s%3600/60), x = String(s%60).padStart(2,"0"); return h ? h + ":" + String(m).padStart(2,"0") + ":" + x : m + ":" + x; };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let euInfo = null;  // /api/eu: quem entrou, senha própria, canal conectado
const n = (v) => { const x = Number(v); return Number.isFinite(x) ? x : 0; };
const safeId = (id) => /^[A-Za-z0-9_-]{6,20}$/.test(String(id||"")) ? String(id) : null;
const store = { get(k,d){ try{ const v = localStorage.getItem(k); return v==null?d:v; }catch(e){ return d; } }, set(k,v){ try{ localStorage.setItem(k,v); }catch(e){} } };

const SOURCE_NAMES = {SHORTS:"Feed de Shorts",YT_SEARCH:"Busca do YouTube",YT_CHANNEL:"Página do canal",SUBSCRIBER:"Inscritos (início e feed)",YT_OTHER_PAGE:"Outras páginas do YouTube",NO_LINK_OTHER:"Direto ou desconhecido",NOTIFICATION:"Notificações",RELATED_VIDEO:"Vídeos sugeridos",PLAYLIST:"Playlists",EXT_URL:"Sites e apps externos",END_SCREEN:"Tela final",HASHTAGS:"Hashtags",ADVERTISING:"Anúncios",ANNOTATION:"Cards",CAMPAIGN_CARD:"Campanhas",SOUND_PAGE:"Página de áudio",LIVE_REDIRECT:"Redirecionamento de live",VIDEO_REMIXES:"Remixes",PRODUCT_PAGE:"Página de produto",SHORTS_CONTENT_LINKS:"Links em Shorts"};
const GENDER_NAMES = {female:"Mulheres",male:"Homens",user_specified:"Outro"};
const AGE_NAMES = {"age13-17":"13 a 17","age18-24":"18 a 24","age25-34":"25 a 34","age35-44":"35 a 44","age45-54":"45 a 54","age55-64":"55 a 64","age65-":"65 ou mais"};
const DEVICE_NAMES = {MOBILE:"Celular",DESKTOP:"Computador",TV:"TV",TABLET:"Tablet",GAME_CONSOLE:"Videogame",UNKNOWN_PLATFORM:"Outros"};
const OS_NAMES = {ANDROID:"Android",IOS:"iPhone / iPad",WINDOWS:"Windows",MACINTOSH:"Mac",LINUX:"Linux",SMART_TV:"Smart TV",WEBOS:"LG (webOS)",TIZEN:"Samsung (Tizen)",ROKUOS:"Roku",PLAYSTATION:"PlayStation",XBOX:"Xbox",NINTENDO_SWITCH:"Nintendo Switch",AMAZON_FIREOS:"Fire TV",CHROMECAST:"Chromecast",OTHER:"Outros"};
const PLAYBACK_NAMES = {SHORTS_FEED:"Feed de Shorts",WATCH:"Página do vídeo",BROWSE:"Início e inscrições",CHANNEL:"Página do canal",SEARCH:"Resultados da busca",EMBEDDED:"Incorporado em outro site",EXTERNAL_APP:"Outro app",MOBILE:"App (antigo)",YT_OTHER:"Outras páginas do YouTube"};
const TYPE_NAMES = {shorts:"Shorts",videoOnDemand:"Vídeos longos",liveStream:"Lives",creatorContentTypeUnspecified:"Outros",story:"Stories"};
const DAYS = ["domingo","segunda","terça","quarta","quinta","sexta","sábado"];

// ---------- estado ----------
const S = {
  mode: store.get("bc.mode","simples"),
  tab: store.get("bc.tab","geral"),
  plat: store.get("bc.plat","yt") === "ig" ? "ig" : "yt",  // painel do YouTube ou do Instagram
  per: store.get("bc.per", store.get("bc.days","28")) || "28",
  ini: store.get("bc.ini",""), fimC: store.get("bc.fim",""), criado: store.get("bc.criado",""),
  days: 28,
  ans: "simples",
  data: {}, // key -> {status, rows, err, at}
};
const KEYS = ["canal","videos","diarias","porVideo","melhores","tipos","fontes","dia","comp","publico"];
KEYS.forEach(k => S.data[k] = {status:"loading", rows:null, err:null, at:null});

function dateStr(d){ return d.toISOString().slice(0,10); }
// Período escolhido no topo: últimos N dias, este mês, mês passado, este ano, ano passado, todo o período ou personalizado.
// O YouTube fecha os números com ~1 dia de atraso, então o fim é sempre no máximo ontem.
const PER_OK = ["7","28","90","365","mes","mesant","ano","anoant","tudo","custom"];
function periodo(){
  const ontem = new Date(Date.now() - 86400000), hoje = dateStr(ontem);
  const y = ontem.getUTCFullYear(), m = ontem.getUTCMonth();
  const d = (a, b, c) => dateStr(new Date(Date.UTC(a, b, c)));
  const nomeMes = (a, b) => new Date(Date.UTC(a, b, 15)).toLocaleDateString("pt-BR", {month:"long", year:"numeric", timeZone:"UTC"});
  const br = (x) => x.split("-").reverse().join("/");
  let inicio, fim = hoje, rotulo;
  switch (S.per){
    case "mes": inicio = d(y, m, 1); rotulo = nomeMes(y, m) + " (até ontem)"; break;
    case "mesant": inicio = d(y, m-1, 1); fim = d(y, m, 0); rotulo = nomeMes(y, m-1); break;
    case "ano": inicio = d(y, 0, 1); rotulo = "o ano de " + y + " (até ontem)"; break;
    case "anoant": inicio = d(y-1, 0, 1); fim = d(y-1, 11, 31); rotulo = "o ano de " + (y-1); break;
    case "tudo": inicio = S.criado || d(y-1, m, 1); rotulo = "todo o período do canal (desde " + br(inicio) + ")"; break;
    case "custom": {
      const ok = (x) => /^\d{4}-\d{2}-\d{2}$/.test(x || "");
      fim = ok(S.fimC) && S.fimC < hoje ? S.fimC : hoje;
      inicio = ok(S.ini) && S.ini <= fim ? S.ini : fim;
      rotulo = "de " + br(inicio) + " a " + br(fim); break;
    }
    default: { const N = Number(S.per) || 28; inicio = dateStr(new Date(ontem.getTime() - (N-1)*86400000)); rotulo = N === 365 ? "últimos 12 meses" : "últimos " + N + " dias"; }
  }
  S.days = Math.max(1, Math.round((Date.parse(fim) - Date.parse(inicio)) / 86400000) + 1);
  return {inicio, fim, rotulo};
}
// Muitos dias viram barras finas demais: agrupa por semana (até 2 anos) ou por mês
function agrupar(diarias){
  if (diarias.length <= 120) return {rows:diarias, unidade:"dia", fmt:shortDate, tip:shortDate};
  const porMes = diarias.length > 730, grupos = new Map();
  diarias.forEach((d, i) => {
    const k = porMes ? String(d.day).slice(0, 7) : diarias[i - i % 7].day;
    const g = grupos.get(k) || {day:k, views:0, estimatedMinutesWatched:0, subscribersGained:0, subscribersLost:0, likes:0, shares:0};
    for (const c of ["views","estimatedMinutesWatched","subscribersGained","subscribersLost","likes","shares"]) g[c] += n(d[c]);
    grupos.set(k, g);
  });
  const mes = (k) => { const [a, b] = String(k).split("-"); return ["jan","fev","mar","abr","mai","jun","jul","ago","set","out","nov","dez"][Number(b)-1] + "/" + String(a).slice(2); };
  return porMes ? {rows:[...grupos.values()], unidade:"mês", fmt:mes, tip:mes}
                : {rows:[...grupos.values()], unidade:"semana", fmt:shortDate, tip:(k) => "semana de " + shortDate(k)};
}
function range(days){ const end = new Date(Date.now() - 86400000); const start = new Date(end.getTime() - (days-1)*86400000); return {inicio:dateStr(start), fim:dateStr(end)}; }

// Converte a resposta do conector em linhas
function toRows(result){
  const p = result && result.payload;
  if (Array.isArray(p)) return p;
  if (p && typeof p === "object"){
    for (const k of ["rows","data","items","result","results","videos","dias"]) if (Array.isArray(p[k])) return p[k];
    const texts = (result.content||[]).filter(b => b && b.type === "text");
    if (texts.length > 1){
      const out = []; for (const b of texts){ try{ out.push(JSON.parse(b.text)); }catch(e){} }
      if (out.length) return out;
    }
    return p;
  }
  const texts = (result && result.content || []).filter(b => b && b.type === "text");
  const out = [];
  for (const b of texts){ try{ const j = JSON.parse(b.text); if (Array.isArray(j)) out.push(...j); else out.push(j); }catch(e){} }
  return out.length === 1 && !Array.isArray(out[0]) && texts.length === 1 ? out[0] : out;
}
const asArr = (v) => Array.isArray(v) ? v : (v && typeof v === "object" ? [v] : []);


// ---------- conversa com o servidor ----------
async function api(path, opts){
  opts = opts || {};
  const headers = Object.assign({"X-Painel":"1"}, opts.json !== undefined ? {"Content-Type":"application/json"} : {}, opts.headers || {});
  let r;
  try{
    r = await fetch(path, {method: opts.method || "GET", headers, body: opts.json !== undefined ? JSON.stringify(opts.json) : opts.body, credentials:"same-origin"});
  }catch(e){ throw {code:"rede", message:"Sem conexão com o painel."}; }
  let j = null; try{ j = await r.json(); }catch(e){}
  if (r.status === 401 && !path.endsWith("/login")) showLogin();
  if (!r.ok) throw {code:"http_" + r.status, status:r.status, message:(j && j.erro) || ("Erro " + r.status)};
  return j;
}
function errCopy(e){
  const c = e && e.code;
  if (c === "rede") return "Sem conexão com o painel. Confira a internet e clique em Atualizar.";
  if (c === "http_401") return "Entre com a senha do painel.";
  if ((c === "http_502" || c === "http_503" || c === "http_504") && /^Erro \d+$/.test(e.message || "")) return "O servidor do painel está reiniciando ou fora do ar. Espere uns segundos e clique em Atualizar.";
  if (c === "http_502") return "O YouTube devolveu um erro: " + (e.message || "sem detalhe") + ". Se for de autorização, rode o autorizar.py de novo (README).";
  if (c === "http_429") return e.message;
  return (e && e.message) || "Não deu para buscar os dados agora. Clique em Atualizar.";
}
const DENIALS = new Set(["http_401"]);
let rq = 0;
function scheduleRender(){ if (rq) return; rq = requestAnimationFrame(() => { rq = 0; render(); }); }
function toast(msg, ms){ const t = document.createElement("div"); t.className = "toast"; t.textContent = msg; document.body.appendChild(t); setTimeout(() => t.remove(), ms || 2600); }

// Filtro de formato no topo: cada painel tem o seu
const FORMATOS = {
  yt: [["","Todos os formatos"],["shorts","Shorts"],["longos","Vídeos longos"],["lives","Ao vivo"]],
  ig: [["","Todos os formatos"],["feed","Feed (fotos e carrosséis)"],["reels","Reels"],["stories","Stories"]],
};
const fmtAtual = () => { const v = store.get("bc.fmt." + S.plat, ""); return FORMATOS[S.plat].some(o => o[0] === v) ? v : ""; };
function montarFormato(){
  const sel = $("formato"); sel.textContent = "";
  for (const [v, t] of FORMATOS[S.plat]){ const o = el("option", "", t); o.value = v; sel.appendChild(o); }
  sel.value = fmtAtual();
  sel.classList.toggle("filtrando", !!sel.value);
}
function inputs(){
  const p = periodo(), r = {inicio:p.inicio, fim:p.fim};
  const ft = store.get("bc.fmt.yt", ""), rf = ft ? {...r, tipo:ft} : r;
  return {
    canal:["canal_resumo", {}],
    videos:["listar_videos", {limite:50}],
    diarias:["metricas_diarias", rf],
    porVideo:["metricas_por_video", {...rf, limite:50}],
    melhores:["melhores_videos", {...rf, top:20}],
    tipos:["shorts_vs_longos", r],
    fontes:["fontes_de_trafego", rf],
    dia:["melhor_dia_para_postar", {limite:60}],
    comp: S.per === "tudo" ? null : ["comparar_periodos", rf],
    publico:["perfil_do_publico", rf],
  };
}
let loadGen = 0;
function loadAll(fresh){
  if (fresh && S.plat === "ig"){ IG.at = null; igLoad(true); }
  // "Todo o período" começa na data de criação do canal: busca ela antes, se ainda não souber
  if (S.per === "tudo" && !S.criado){
    const gen0 = ++loadGen;
    api("/api/dados/canal_resumo").then(j => {
      if (gen0 !== loadGen) return;
      const c = j && j.dados && j.dados.criado_em;
      S.criado = /^\d{4}-\d{2}-\d{2}$/.test(c || "") ? c : "2005-04-23"; store.set("bc.criado", S.criado); loadAll(fresh);
    }, () => { if (gen0 === loadGen){ S.criado = "2005-04-23"; loadAll(fresh); } });
    return;
  }
  const gen = ++loadGen, map = inputs();
  for (const k of KEYS){
    if (!map[k]){ S.data[k] = {status:"ok", rows:null, err:null, at:null}; continue; }
    const [tool, args] = map[k];
    const qs = new URLSearchParams(Object.entries(args).map(([a,b]) => [a, String(b)]));
    if (fresh) qs.set("fresco","1");
    S.data[k] = {...S.data[k], status:"loading"};
    api("/api/dados/" + tool + "?" + qs).then(j => {
      if (gen !== loadGen) return;
      S.data[k] = {status:"ok", rows:j.dados, err:null, at:j.em};
      scheduleRender();
    }, e => {
      if (gen !== loadGen) return;
      const d = S.data[k];
      S.data[k] = {status:"error", rows: DENIALS.has(e.code) ? null : d.rows, err:e, at:d.at};
      scheduleRender();
    });
  }
  scheduleRender();
}

// ---------- abas ----------
const SECOES_YT = [
  {id:"numeros", label:"Números", abas:[["geral","Visão geral"],["videos","Vídeos",1],["audiencia","Audiência",1],["retencao","Retenção",1]]},
  {id:"conteudo", label:"Conteúdo", abas:[["recs","Recomendações"],["antes","Antes de postar"],["gerenciar","Meus vídeos"],["agendar","Agendados"],["upload","Enviar vídeo"]]},
  {id:"conversas", label:"Conversas", abas:[["comentarios","Comentários"],["recados","Recados"],["atividade","Atividade"]]},
  {id:"claude", label:"Claude", abas:[["chat","Pergunte ao Claude"]]},
  {id:"ajuda", label:"Ajuda", abas:[["suporte","Suporte"]]},
];
const SECOES_IG = [
  {id:"numeros", label:"Números", abas:[["ig_geral","Visão geral"],["ig_posts","Posts",1],["ig_publico","Público",1]]},
  {id:"conversas", label:"Conversas", abas:[["ig_coment","Comentários"],["recados","Recados"],["atividade","Atividade"]]},
  {id:"claude", label:"Claude", abas:[["chat","Pergunte ao Claude"]]},
  {id:"ajuda", label:"Ajuda", abas:[["suporte","Suporte"]]},
];
const secoes = () => S.plat === "ig" ? SECOES_IG : SECOES_YT;
const INICIO = {yt:"geral", ig:"ig_geral"};
const abasVisiveis = (sec) => sec.abas.filter(a => !a[2] || S.mode === "detalhado");
const secaoDa = (tab) => secoes().find(s => s.abas.some(a => a[0] === tab)) || secoes()[0];
const ultimaAba = {};
function irPara(id){
  S.tab = id; store.set("bc.tab", id); store.set("bc.tab." + S.plat, id); ultimaAba[S.plat + secaoDa(id).id] = id;
  renderTabs(); render();
  if (id === "comentarios" && typeof loadComentarios === "function") loadComentarios(false);
  if (id === "atividade" && typeof loadAtividade === "function") loadAtividade();
}
function botaoAba(label, ativo, comPonto, onclick){
  const b = document.createElement("button"); b.type = "button";
  b.setAttribute("role","tab"); b.textContent = label; b.setAttribute("aria-selected", String(ativo));
  if (comPonto){ const d = document.createElement("span"); d.className = "dot"; d.title = "Recado novo"; b.appendChild(d); }
  b.onclick = onclick; return b;
}
const ICONES = {
  geral:'<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>', videos:'<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M10 9.5l4.5 2.5-4.5 2.5z"/>',
  audiencia:'<circle cx="9" cy="8" r="3.2"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6M16 11a3 3 0 1 0 0-6M21 20c0-2.8-1.7-5-4-5.7"/>',
  retencao:'<path d="M3 5c4 0 5 3 9 6s6 6 9 6"/><path d="M3 20h18"/>', recs:'<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z"/>',
  antes:'<path d="M9 11l2 2 4-4"/><rect x="4" y="3" width="16" height="18" rx="3"/>', gerenciar:'<path d="M4 6h16M4 12h16M4 18h10"/>',
  agendar:'<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/>', upload:'<path d="M12 16V4M7 9l5-5 5 5M4 20h16"/>',
  comentarios:'<path d="M4 5h16v11H9l-5 4z"/>', recados:'<path d="M4 4h16v16H4z"/><path d="M4 9h16"/>', atividade:'<path d="M3 12h4l3-8 4 16 3-8h4"/>',
  chat:'<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>', suporte:'<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6M12 17h.01"/>',
  ig_geral:'<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>', ig_posts:'<rect x="3" y="3" width="8" height="8" rx="2"/><rect x="13" y="3" width="8" height="8" rx="2"/><rect x="3" y="13" width="8" height="8" rx="2"/><rect x="13" y="13" width="8" height="8" rx="2"/>',
  ig_publico:'<circle cx="9" cy="8" r="3.2"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6M16 11a3 3 0 1 0 0-6M21 20c0-2.8-1.7-5-4-5.7"/>', ig_coment:'<path d="M4 5h16v11H9l-5 4z"/>',
};
function nomeAba(id){ for (const sec of secoes()) for (const a of sec.abas) if (a[0] === id) return a[1]; return ""; }
function renderTabs(){
  if (!secoes().some(s => abasVisiveis(s).some(a => a[0] === S.tab))) S.tab = INICIO[S.plat];
  const nav = $("tabs"); nav.textContent = "";
  for (const sec of secoes()){
    const vis = abasVisiveis(sec); if (!vis.length) continue;
    const g = el("div","grupo"); g.appendChild(el("span","grupo-tit", sec.label));
    for (const [id, label] of vis){
      const b = document.createElement("button"); b.type = "button";
      b.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true">' + (ICONES[id] || ICONES.geral) + "</svg>";
      b.appendChild(el("span","", label));
      if (id === S.tab) b.setAttribute("aria-current","page");
      if (id === "recados" && rcUnread && S.tab !== "recados"){ const d = el("span","dot"); d.title = "Recado novo"; b.appendChild(d); }
      if (id === "suporte" && typeof supTemNovo === "function" && supTemNovo()){ const d = el("span","dot"); d.title = "Resposta nova do suporte"; b.appendChild(d); }
      b.onclick = () => { irPara(id); fecharMenu(); window.scrollTo({top:0}); };
      g.appendChild(b);
    }
    nav.appendChild(g);
  }
  $("tituloAba").textContent = nomeAba(S.tab);
  document.querySelectorAll("section[data-tab]").forEach(s => { s.hidden = s.dataset.tab !== S.tab; });
  document.querySelectorAll("#plat button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.plat === S.plat)));
  document.documentElement.dataset.plat = S.plat;
  $("modeSimple").setAttribute("aria-pressed", String(S.mode === "simples"));
  $("modeDetail").setAttribute("aria-pressed", String(S.mode === "detalhado"));
  $("simpleSummary").hidden = S.mode !== "simples";
  $("detailCharts").hidden = S.mode !== "detalhado";
}

// ---------- gráficos ----------
function niceMax(v){ if (v <= 0) return 1; const p = Math.pow(10, Math.floor(Math.log10(v))); const m = v/p; return (m<=1?1:m<=2?2:m<=5?5:10)*p; }
function shortDate(s){ const [y,m,d] = String(s).split("-"); return d && m ? d + "/" + m : String(s); }

function barChart(el, labels, series, opts){
  opts = opts || {};
  const W = Math.max(260, el.clientWidth || 600), H = opts.h || 190, L = 36, R = 8, T = 10, B = 24;
  const nPts = labels.length;
  if (!nPts){ el.innerHTML = '<div class="empty">Sem dados no período.</div>'; return; }
  const stacked = !!opts.mirror; // série 0 para cima, série 1 para baixo
  const maxUp = Math.max(0, ...series[0].values);
  const maxDn = stacked ? Math.max(0, ...series[1].values) : 0;
  const top = niceMax(maxUp), bot = stacked ? niceMax(maxDn || 0.0001) * (maxDn ? 1 : 0) : 0;
  const ih = H - T - B, iw = W - L - R;
  const scale = ih / (top + bot || 1);
  const y0 = T + top*scale;
  const bw = iw / nPts, gap = Math.min(4, bw*0.25);
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(opts.label||"gráfico")}">`;
  const ticks = top < 4 ? [0, top] : [0, top/2, top];
  for (const t of ticks){ const y = y0 - t*scale; s += `<line x1="${L}" x2="${W-R}" y1="${y}" y2="${y}" stroke="var(--line)"/><text x="${L-6}" y="${y+3}" text-anchor="end">${esc(fmt.format(Math.round(t)))}</text>`; }
  if (bot){ const y = y0 + bot*scale; s += `<line x1="${L}" x2="${W-R}" y1="${y}" y2="${y}" stroke="var(--line)"/><text x="${L-6}" y="${y+3}" text-anchor="end">-${esc(fmt.format(Math.round(bot)))}</text>`; }
  const every = Math.ceil(nPts / Math.max(2, Math.floor(iw/56)));
  for (let i=0;i<nPts;i++){
    const x = L + i*bw + gap/2, w = Math.max(1, bw-gap);
    const v = series[0].values[i];
    const h = v*scale;
    s += `<rect x="${x}" y="${y0-h}" width="${w}" height="${Math.max(h, v>0?1:0)}" rx="2" fill="${series[0].color||"var(--accent)"}"/>`;
    if (stacked){ const v2 = series[1].values[i]; s += `<rect x="${x}" y="${y0}" width="${w}" height="${v2*scale}" rx="2" fill="${series[1].color||"var(--bad)"}"/>`; }
    if (i % every === 0) s += `<text x="${x+w/2}" y="${H-6}" text-anchor="middle">${esc(opts.xfmt ? opts.xfmt(labels[i]) : labels[i])}</text>`;
  }
  s += `<line x1="${L}" x2="${W-R}" y1="${y0}" y2="${y0}" stroke="var(--muted)" stroke-opacity=".5"/>`;
  s += `<rect class="hit" x="${L}" y="${T}" width="${iw}" height="${ih}" fill="transparent"/></svg><div class="tip" hidden></div>`;
  el.innerHTML = s;
  const tip = el.querySelector(".tip"), svg = el.querySelector("svg");
  svg.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect(); const px = (ev.clientX - r.left) * (W / r.width);
    const i = Math.min(nPts-1, Math.max(0, Math.floor((px - L)/bw)));
    const parts = [opts.tipLabel ? opts.tipLabel(labels[i]) : labels[i]];
    series.forEach(se => parts.push(se.name + ": " + fmt.format(se.values[i])));
    tip.textContent = parts.join(" · ");
    tip.hidden = false;
    const cx = (L + i*bw + bw/2) * (r.width / W);
    tip.style.left = Math.min(Math.max(cx, 70), r.width - 70) + "px";
    tip.style.top = (T + 4) + "px";
  });
  svg.addEventListener("mouseleave", () => { tip.hidden = true; });
}

// Eixo Y da retenção: vai até 100% ou, em Shorts que repetem (> 100%), até o maior valor arredondado para cima
function eixoRetencao(vals){
  const pico = Math.max(1, ...vals.filter(Number.isFinite));
  const passo = pico <= 1.5 ? 0.25 : pico <= 3 ? 0.5 : Math.ceil(pico/4);
  const max = Math.ceil(pico/passo - 1e-9)*passo, marcas = [];
  for (let i = 0; i*passo <= max + 1e-9; i++) marcas.push(i*passo);
  return {max, marcas};
}
function lineChart(el, pts, opts){
  const W = Math.max(260, el.clientWidth || 600), H = 220, L = 40, R = 10, T = 12, B = 26;
  if (!pts.length){ el.innerHTML = '<div class="empty">Sem dados de retenção para este vídeo ainda.</div>'; return; }
  const iw = W-L-R, ih = H-T-B;
  const eixo = eixoRetencao([...pts.map(p => p.a), ...pts.map(p => p.rel || 0)]), maxY = eixo.max;
  const X = (r) => L + r*iw, Y = (v) => T + ih - (v/maxY)*ih;
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Curva de retenção">`;
  for (const t of eixo.marcas){ s += `<line x1="${L}" x2="${W-R}" y1="${Y(t)}" y2="${Y(t)}" stroke="var(--line)"/><text x="${L-6}" y="${Y(t)+3}" text-anchor="end">${Math.round(t*100)}%</text>`; }
  for (const t of [0, 0.25, 0.5, 0.75, 1]){ const lbl = opts.dur ? fmtDur(t*opts.dur) : (t*100)+"%"; s += `<text x="${X(t)}" y="${H-8}" text-anchor="middle">${esc(lbl)}</text>`; }
  const path = (key) => pts.map((p,i) => (i?"L":"M") + X(p.x).toFixed(1) + " " + Y(p[key]).toFixed(1)).join(" ");
  s += `<path d="${path("a")} L ${X(pts[pts.length-1].x)} ${Y(0)} L ${X(pts[0].x)} ${Y(0)} Z" fill="var(--accent)" fill-opacity=".12"/>`;
  s += `<path d="${path("a")}" fill="none" stroke="var(--accent)" stroke-width="2"/>`;
  s += `<path d="${path("rel")}" fill="none" stroke="var(--chart2)" stroke-width="1.5" stroke-dasharray="4 4"/>`;
  if (opts.drop != null){ const x = X(opts.drop); s += `<line x1="${x}" x2="${x}" y1="${T}" y2="${T+ih}" stroke="var(--bad)" stroke-dasharray="2 3"/><text x="${Math.min(x+4, W-R-60)}" y="${T+10}" style="fill:var(--bad)" text-anchor="start">maior queda</text>`; }
  s += `<rect x="${L}" y="${T}" width="${iw}" height="${ih}" fill="transparent"/></svg><div class="tip" hidden></div>`;
  el.innerHTML = s;
  const tip = el.querySelector(".tip"), svg = el.querySelector("svg");
  svg.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect(); const px = (ev.clientX - r.left) * (W / r.width);
    const rx = Math.min(1, Math.max(0, (px - L)/iw));
    let best = pts[0]; for (const p of pts) if (Math.abs(p.x-rx) < Math.abs(best.x-rx)) best = p;
    const when = opts.dur ? fmtDur(best.x*opts.dur) : Math.round(best.x*100) + "% do vídeo";
    tip.textContent = when + " · " + Math.round(best.a*100) + "% assistindo · " + Math.round(best.rel*100) + "% vs parecidos";
    tip.hidden = false; tip.style.left = Math.min(Math.max(X(best.x)*(r.width/W), 90), r.width-90) + "px"; tip.style.top = (Y(best.a)*(r.height/H)) + "px";
  });
  svg.addEventListener("mouseleave", () => { tip.hidden = true; });
}

function hbars(el, items, valueFmt){
  if (!items.length){ el.innerHTML = '<div class="empty">Sem dados no período.</div>'; return; }
  const max = Math.max(...items.map(i => i.v), 1);
  el.className = "hbar"; el.textContent = "";
  for (const it of items){
    const a = document.createElement("span"); a.textContent = it.label;
    const b = document.createElement("span"); b.className = "num"; b.textContent = valueFmt(it);
    const t = document.createElement("div"); t.className = "track";
    const f = document.createElement("div"); f.className = "fill"; f.style.width = (it.v/max*100).toFixed(1) + "%";
    if (it.color) f.style.background = it.color;
    t.appendChild(f); el.append(a,b,t);
  }
}

// ---------- dados derivados ----------
function videosMerged(){
  const pv = asArr(S.data.porVideo.rows), best = asArr(S.data.melhores.rows), all = asArr(S.data.videos.rows);
  const notaBy = {}; best.forEach(b => { notaBy[b.video] = b; });
  const shortBy = {}; all.forEach(v => { shortBy[v.id] = v.short; });
  return pv.map(v => {
    const b = notaBy[v.video] || {};
    const isShort = shortBy[v.video] != null ? !!shortBy[v.video] : n(v.duracao_s) <= 180;
    const views = n(v.views);
    return {
      id: v.video, titulo: v.titulo || "(sem título)", publicado: v.publicado || "", dur: n(v.duracao_s), short: isShort,
      views, minutos: n(v.estimatedMinutesWatched), durMedia: n(v.averageViewDuration), pct: n(v.averageViewPercentage),
      inscritos: n(v.subscribersGained), curtidas: Math.max(0, n(v.likes)), comentarios: n(v.comments), compart: n(v.shares),
      nota: b.nota != null ? n(b.nota) : null,
      curtPorMil: views ? Math.max(0, n(v.likes))/views*1000 : 0,
    };
  });
}
function videoUrl(v){ const id = safeId(v.id); if (!id) return null; return v.short ? "https://www.youtube.com/shorts/" + id : "https://www.youtube.com/watch?v=" + id; }
function pctGood(v){ return v.short ? (v.pct >= 60 ? "ok" : v.pct >= 40 ? "warn" : "bad") : (v.pct >= 40 ? "ok" : v.pct >= 25 ? "warn" : "bad"); }

// ---------- render ----------
function setUpdated(){
  if (S.plat === "ig"){
    const t = IG.at ? new Date(IG.at) : null;
    $("updated").textContent = t ? "Dados de " + t.toLocaleString("pt-BR",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"}) : (igInfo().conectado ? "Buscando dados do Instagram…" : "Instagram ainda não conectado.");
    return;
  }
  const ats = KEYS.map(k => S.data[k].at).filter(Boolean);
  const loading = KEYS.some(k => S.data[k].status === "loading");
  if (!ats.length){ $("updated").textContent = loading ? "Buscando dados do YouTube…" : "Sem dados carregados."; return; }
  const t = new Date(Math.min(...ats));
  $("updated").textContent = "Dados de " + t.toLocaleString("pt-BR",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"}) + (loading ? " · atualizando…" : "");
}
function renderBanner(){
  const b = $("banner");
  if (S.plat === "ig"){ b.hidden = true; return; }
  if (euInfo && euInfo.google && !euInfo.google.conectado && euInfo.google.pode_conectar){ b.hidden = true; return; }  // o aviso "Conecte o canal" já explica
  if (S.fromSnap){
    b.hidden = false; b.className = "banner";
    b.textContent = "Mostrando a cópia salva dos dados do canal (" + new Date(S.fromSnap.at).toLocaleString("pt-BR",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"}) + ", últimos " + S.fromSnap.dias + " dias). Esta conta não permite buscar ao vivo; a cópia é atualizada pelo Claude.";
    return;
  }
  const errs = KEYS.map(k => S.data[k]).filter(d => d.status === "error");
  if (!errs.length){ b.hidden = true; return; }
  const codes = new Set(errs.map(e => e.err && e.err.code));
  const msg = codes.size === 1 ? errCopy(errs[0].err) : "Algumas partes do painel não carregaram: " + errCopy(errs[0].err);
  b.hidden = false; b.className = "banner" + (errs.some(e => DENIALS.has(e.err && e.err.code)) ? " bad" : "");
  b.textContent = "";
  const p = document.createElement("span"); p.textContent = msg; b.appendChild(p);
  const btn = document.createElement("button"); btn.className = "btn"; btn.textContent = "Tentar de novo";
  btn.onclick = () => loadAll(true); b.appendChild(btn);
}

function kpi(label, value, sub, chip){
  const c = document.createElement("div"); c.className = "card kpi";
  const l = document.createElement("span"); l.className = "eyebrow"; l.textContent = label;
  const v = document.createElement("span"); v.className = "value"; v.textContent = value;
  c.append(l, v);
  if (sub || chip){
    const s = document.createElement("span"); s.className = "sub";
    if (chip){ const ch = document.createElement("span"); ch.className = "chip " + (chip.kind||""); ch.textContent = chip.text; s.appendChild(ch); s.append(" "); }
    if (sub) s.append(sub);
    c.appendChild(s);
  }
  return c;
}
function delta(cur, prev){
  if (!prev && !cur) return {text:"sem mudança", kind:"neutral"};
  if (!prev) return {text:"novo", kind:""};
  const d = (cur-prev)/prev*100;
  return {text:(d>=0?"+":"") + fmt1.format(d) + "%", kind: d >= 0 ? "" : "bad"};
}

function renderGeral(){
  const canal = S.data.canal.rows && !Array.isArray(S.data.canal.rows) ? S.data.canal.rows : null;
  if (canal && S.plat === "yt") $("channelLine").textContent = "YouTube · " + (canal.canal || "canal");
  const comp = S.data.comp.rows && !Array.isArray(S.data.comp.rows) ? S.data.comp.rows : null;
  const diarias = asArr(S.data.diarias.rows);
  const tot = diarias.reduce((a,d) => ({v:a.v+n(d.views), m:a.m+n(d.estimatedMinutesWatched), g:a.g+n(d.subscribersGained), l:a.l+n(d.subscribersLost), c:a.c+n(d.likes), s:a.s+n(d.shares)}), {v:0,m:0,g:0,l:0,c:0,s:0});
  const k = $("kpis"); k.textContent = "";
  const dash = "—";
  k.appendChild(kpi("Inscritos", canal ? fmt.format(n(canal.inscritos)) : dash, canal ? "total do canal" : ""));
  if (comp){
    k.appendChild(kpi("Views no período", fmt.format(n(comp.atual && comp.atual.views)), "vs período anterior", delta(n(comp.atual&&comp.atual.views), n(comp.anterior&&comp.anterior.views))));
    k.appendChild(kpi("Minutos assistidos", fmt.format(n(comp.atual && comp.atual.minutos)), "vs período anterior", delta(n(comp.atual&&comp.atual.minutos), n(comp.anterior&&comp.anterior.minutos))));
  } else {
    k.appendChild(kpi("Views no período", diarias.length ? fmt.format(tot.v) : dash, periodo().rotulo));
    k.appendChild(kpi("Minutos assistidos", diarias.length ? fmt.format(tot.m) : dash, ""));
  }
  if (S.mode === "detalhado"){
    k.appendChild(kpi("Inscritos no período", diarias.length ? (tot.g - tot.l >= 0 ? "+" : "") + fmt.format(tot.g - tot.l) : dash, diarias.length ? fmt.format(tot.g) + " entraram · " + fmt.format(tot.l) + " saíram" : ""));
    k.appendChild(kpi("Views totais", canal ? fmt.format(n(canal.views_totais)) : dash, canal ? fmt.format(n(canal.videos)) + " vídeos publicados" : ""));
    k.appendChild(kpi("Curtidas e compartilh.", diarias.length ? fmt.format(Math.max(0, tot.c)) + " · " + fmt.format(Math.max(0, tot.s)) : dash, "no período"));
  } else {
    k.appendChild(kpi("Vídeos publicados", canal ? fmt.format(n(canal.videos)) : dash, canal ? fmt.format(n(canal.views_totais)) + " views desde o início" : ""));
  }

  // gráfico de views
  const G = agrupar(diarias), serie = G.rows, labels = serie.map(d => d.day);
  $("dailyCard").querySelector("h2").textContent = "Views por " + G.unidade;
  const hMin = $("chartMin").parentElement.querySelector("h3"); if (hMin) hMin.textContent = "Minutos assistidos por " + G.unidade;
  if (S.data.diarias.status === "loading" && !diarias.length) $("chartViews").innerHTML = '<div class="empty">Carregando…</div>';
  else barChart($("chartViews"), labels, [{name:"views", values: serie.map(d => n(d.views))}], {xfmt: G.fmt, tipLabel: G.tip, label:"Views por " + G.unidade});
  if (serie.length){
    let bi = 0; serie.forEach((d,i) => { if (n(d.views) > n(serie[bi].views)) bi = i; });
    $("dailyNote").textContent = "Pico: " + fmt.format(n(serie[bi].views)) + " em " + G.tip(serie[bi].day);
  } else $("dailyNote").textContent = "";
  if (S.mode === "detalhado" && diarias.length){
    barChart($("chartMin"), labels, [{name:"minutos", values: serie.map(d => n(d.estimatedMinutesWatched)), color:"var(--chart2)"}], {xfmt: G.fmt, tipLabel: G.tip, h:160, label:"Minutos por " + G.unidade});
    barChart($("chartSubs"), labels, [{name:"ganhos", values: serie.map(d => n(d.subscribersGained))},{name:"perdidos", values: serie.map(d => n(d.subscribersLost)), color:"var(--bad)"}], {xfmt: G.fmt, tipLabel: G.tip, h:160, mirror:true, label:"Inscritos"});
  }

  // top vídeos
  const vids = videosMerged().filter(v => v.nota != null).sort((a,b) => b.nota - a.nota).slice(0, S.mode === "detalhado" ? 8 : 3);
  const ol = $("topList"); ol.textContent = "";
  if (!vids.length){ const li = document.createElement("li"); li.className = "empty"; li.textContent = S.data.melhores.status === "loading" ? "Carregando…" : "Nenhum vídeo com dados no período."; ol.appendChild(li); }
  vids.forEach((v,i) => {
    const li = document.createElement("li"); li.className = "vrow";
    const r = document.createElement("span"); r.className = "rank"; r.textContent = i+1;
    const t = document.createElement("div"); t.className = "vtitle";
    const url = videoUrl(v);
    const ttl = document.createElement(url ? "a" : "span"); ttl.textContent = v.titulo; if (url){ ttl.href = url; ttl.target = "_blank"; ttl.rel = "noopener"; }
    const meta = document.createElement("div"); meta.className = "explain";
    meta.textContent = (v.short ? "Short" : "Vídeo longo") + " · " + fmt.format(v.views) + " views · " + fmt1.format(v.pct) + "% assistido";
    t.append(ttl, meta);
    const c = document.createElement("span"); c.className = "chip " + (v.nota >= 60 ? "" : v.nota >= 40 ? "warn" : "bad"); c.textContent = v.nota;
    li.append(r,t,c); ol.appendChild(li);
  });

  if (S.mode === "simples") renderPlain(diarias, tot);
}

function renderPlain(diarias, tot){
  const ul = $("plainList"); ul.textContent = "";
  const add = (txt, kind) => { const li = document.createElement("li"); li.className = "vrow"; const c = document.createElement("span"); c.className = "chip " + (kind||""); c.textContent = kind === "bad" ? "atenção" : kind === "warn" ? "dica" : "bom"; const p = document.createElement("span"); p.className = "vtitle"; p.textContent = txt; p.style.gridColumn = "2 / 4"; li.append(c,p); ul.appendChild(li); };
  const vids = videosMerged();
  if (!diarias.length && !vids.length){ const li = document.createElement("li"); li.className = "empty"; li.textContent = "Os resumos aparecem quando os dados carregarem."; ul.appendChild(li); return; }
  if (diarias.length){
    add("No período (" + periodo().rotulo + ") o canal teve " + fmt.format(tot.v) + " views e as pessoas assistiram " + fmt.format(tot.m) + " minutos no total.", "");
  }
  const tipos = asArr(S.data.tipos.rows);
  const sh = tipos.find(t => t.creatorContentType === "shorts"), lg = tipos.find(t => t.creatorContentType === "videoOnDemand");
  if (sh && n(sh.views) > 0){
    const share = n(sh.views) / Math.max(1, tipos.reduce((a,t) => a+n(t.views),0)) * 100;
    add("Os Shorts trazem " + fmt1.format(share) + "% das views. São eles que fazem o canal ser descoberto.", "");
  }
  const best = vids.filter(v => v.nota != null).sort((a,b) => b.nota-a.nota)[0];
  if (best) add("O vídeo que melhor funcionou foi “" + best.titulo + "”, com " + fmt.format(best.views) + " views e " + fmt1.format(best.pct) + "% assistido em média.", "");
  const weak = vids.filter(v => v.short && v.views >= 20 && v.pct < 30);
  if (weak.length) add(weak.length + (weak.length > 1 ? " Shorts perderam" : " Short perdeu") + " a maior parte do público no começo (menos de 30% assistido). O início desses vídeos precisa prender mais rápido.", "bad");
  if (tot.g - tot.l <= 1 && tot.v >= 200) add("Muita gente assiste, mas quase ninguém se inscreve. Vale pedir a inscrição no fim do vídeo, com um motivo claro.", "warn");
}

// ---------- vídeos (tabela) ----------
const COLS = [
  ["titulo","Vídeo",false],["publicado","Publicado",false],["tipo","Tipo",false],["views","Views",true],["pct","% assistida",true],
  ["durMedia","Tempo médio",true],["minutos","Minutos",true],["curtidas","Curtidas",true],["compart","Compart.",true],["inscritos","Inscritos",true],["comentarios","Comentários",true],["nota","Nota",true]
];
let sortKey = store.get("bc.sort","views"), sortDir = -1;
function renderVideos(){
  const tbl = $("vtable"), hr = tbl.tHead.rows[0], tb = tbl.tBodies[0];
  hr.textContent = "";
  for (const [k,label] of COLS){
    const th = document.createElement("th"); th.textContent = label + (k === sortKey ? (sortDir < 0 ? " ↓" : " ↑") : "");
    if (k === sortKey) th.setAttribute("aria-sort", sortDir < 0 ? "descending" : "ascending");
    th.onclick = () => { if (sortKey === k) sortDir = -sortDir; else { sortKey = k; sortDir = -1; } store.set("bc.sort", k); renderVideos(); };
    hr.appendChild(th);
  }
  const rows = videosMerged().map(v => ({...v, tipo: v.short ? "Short" : "Longo"}));
  rows.sort((a,b) => { const x = a[sortKey], y = b[sortKey]; if (x == null) return 1; if (y == null) return -1; return (typeof x === "string" ? x.localeCompare(y) : x - y) * sortDir; });
  tb.textContent = "";
  if (!rows.length){ const tr = tb.insertRow(); const td = tr.insertCell(); td.colSpan = COLS.length; td.className = "empty"; td.textContent = S.data.porVideo.status === "loading" ? "Carregando…" : "Nenhum vídeo com views no período."; return; }
  for (const v of rows){
    const tr = tb.insertRow();
    const t = tr.insertCell(); const url = videoUrl(v);
    const a = document.createElement(url ? "a" : "span"); a.textContent = v.titulo; if (url){ a.href = url; a.target = "_blank"; a.rel = "noopener"; a.style.color = "inherit"; }
    t.appendChild(a);
    const cell = (txt, cls) => { const c = tr.insertCell(); c.textContent = txt; if (cls) c.className = cls; return c; };
    cell(v.publicado ? v.publicado.split("-").reverse().join("/") : "—");
    cell(v.tipo);
    cell(fmt.format(v.views), "num");
    const pc = cell("", "num"); const ch = document.createElement("span"); const g = pctGood(v); ch.className = "chip " + (g === "ok" ? "" : g); ch.textContent = fmt1.format(v.pct) + "%"; pc.appendChild(ch);
    cell(fmtDur(v.durMedia) + " / " + fmtDur(v.dur), "num");
    cell(fmt.format(v.minutos), "num");
    cell(fmt.format(v.curtidas), "num");
    cell(fmt.format(v.compart), "num");
    cell(fmt.format(v.inscritos), "num");
    cell(fmt.format(v.comentarios), "num");
    cell(v.nota == null ? "—" : String(v.nota), "num");
  }
}

// ---------- audiência ----------
function renderAudiencia(){
  const f = asArr(S.data.fontes.rows).map(r => ({label: SOURCE_NAMES[r.insightTrafficSourceType] || r.insightTrafficSourceType, v: n(r.views), m: n(r.estimatedMinutesWatched)})).filter(x => x.v > 0).sort((a,b) => b.v-a.v);
  const totF = f.reduce((a,x) => a+x.v, 0) || 1;
  hbars($("sources"), f, it => fmt.format(it.v) + " · " + fmt1.format(it.v/totF*100) + "%");
  const t = asArr(S.data.tipos.rows).map(r => ({label: TYPE_NAMES[r.creatorContentType] || r.creatorContentType, v: n(r.views), pct: n(r.averageViewPercentage), m: n(r.estimatedMinutesWatched), s: n(r.subscribersGained)})).filter(x => x.v > 0 || x.s > 0);
  hbars($("types"), t, it => fmt.format(it.v) + " views · " + fmt1.format(it.pct) + "% assistido · " + fmt.format(it.m) + " min");
  renderPublico();
  const d = asArr(S.data.dia.rows);
  const order = ["segunda","terça","quarta","quinta","sexta","sábado","domingo"];
  const ds = order.map(o => d.find(x => x.dia === o) || {dia:o, videos:0, mediana_views_7d:0});
  barChart($("chartDays"), ds.map(x => x.dia), [{name:"mediana de views", values: ds.map(x => n(x.mediana_views_7d))}], {h:180, xfmt: s => s.slice(0,3), tipLabel: (s) => { const x = ds.find(y => y.dia === s); return s + " (" + (x ? x.videos : 0) + " vídeos)"; }, label:"Melhor dia"});
}

function renderPublico(){
  const P = S.data.publico.rows && !Array.isArray(S.data.publico.rows) ? S.data.publico.rows : {};
  const pct = it => fmt1.format(it.v) + "%";
  const viewsPct = (lista) => { const tot = lista.reduce((a,x) => a+x.v, 0) || 1; return it => fmt.format(it.v) + " · " + fmt1.format(it.v/tot*100) + "%"; };
  const mapa = (rows, campo, nomes, valor) => asArr(rows).map(r => ({label: (nomes && nomes[r[campo]]) || r[campo], v: n(r[valor || "views"])})).filter(x => x.v > 0).sort((a,b) => b.v-a.v);
  const vazio = (id, msg) => { $(id).className = ""; $(id).innerHTML = '<div class="empty"></div>'; $(id).firstChild.textContent = msg; };
  const lista = (id, items, f, msg) => items.length ? hbars($(id), items, f) : vazio(id, msg);
  const oculto = "O YouTube ainda não liberou para este período.";
  lista("demoGenero", mapa(P.genero, "gender", GENDER_NAMES, "viewerPercentage"), pct, oculto);
  const idade = asArr(P.idade).map(r => ({label: AGE_NAMES[r.ageGroup] || r.ageGroup, v: n(r.viewerPercentage)})).filter(x => x.v > 0);
  lista("demoIdade", idade, pct, oculto);
  const regiao = new Intl.DisplayNames(["pt-BR"], {type:"region"});
  const paises = asArr(P.paises).map(r => { let nome = r.country; try { nome = regiao.of(r.country) || r.country; } catch(e){} return {label:nome, v:n(r.views)}; }).filter(x => x.v > 0);
  lista("paises", paises, viewsPct(paises), "Sem dados no período.");
  const ap = mapa(P.dispositivos, "deviceType", DEVICE_NAMES); lista("aparelhos", ap, viewsPct(ap), "Sem dados no período.");
  const so = mapa(P.sistemas, "operatingSystem", OS_NAMES).slice(0, 6); lista("sistemas", so, viewsPct(so), "Sem dados no período.");
  const ond = mapa(P.onde_assistiu, "insightPlaybackLocationType", PLAYBACK_NAMES); lista("ondeAssiste", ond, viewsPct(ond), "Sem dados no período.");
  const ext = mapa(P.sites_externos, "insightTrafficSourceDetail"); lista("sitesExt", ext, it => fmt.format(it.v) + " views", "Nenhuma view vinda de fora do YouTube.");
  const tb = mapa(P.termos_busca, "insightTrafficSourceDetail"); lista("termosBusca", tb, it => fmt.format(it.v) + (it.v === 1 ? " view" : " views"), "Ninguém chegou pela busca no período.");
  renderMapa();
  if (S.data.publico.status === "loading" && !S.data.publico.rows) ["demoGenero","demoIdade","paises","aparelhos","sistemas","ondeAssiste","sitesExt","termosBusca"].forEach(id => vazio(id, "Carregando…"));
}

// ---------- mapa do público (cidades -> estados) ----------
let mapaPer = store.get("mapaPer", "painel"); const mapaCache = {};
function mapaDados(){
  if (mapaPer === "painel") return {st: S.data.publico.status, P: S.data.publico.rows};
  const c = mapaCache[mapaPer];
  if (!c && mapaPer === "tudo" && S.data.videos.status === "loading") return {st:"loading", P:null};
  if (!c){
    mapaCache[mapaPer] = {st:"loading", P:null};
    // "Desde o início" = desde o vídeo mais antigo da lista (o canal é de 2011 e períodos longos deixam o YouTube lento)
    const pubs = asArr(S.data.videos.rows).map(v => v.publicado).filter(Boolean).sort();
    const fim = range(1).fim, ini = mapaPer === "tudo" ? (pubs[0] || range(730).inicio) : range(365).inicio;
    api("/api/dados/perfil_do_publico?" + new URLSearchParams({inicio:ini, fim})).then(j => { mapaCache[mapaPer] = {st:"ok", P:j.dados}; scheduleRender(); },
      e => { mapaCache[mapaPer] = {st:"error", P:null, err:e}; scheduleRender(); });
    return mapaCache[mapaPer];
  }
  return c;
}
// Mapa do Brasil: estados pintados pelo total e uma bolha por cidade. cids: [{nome, uf, lat, lon, v}], ests: [{uf, v, cidades}]
function desenharMapaBR(box, cids, ests, unidade){
  if (typeof BR_MAPA === "undefined"){ box.innerHTML = '<div class="empty">Mapa não carregou.</div>'; return; }
  const M = BR_MAPA, pr = M.proj, NS = "http://www.w3.org/2000/svg";
  const xy = (lat, lon) => [(((lon - pr.lon0) * pr.k) - pr.minx) * pr.s, ((-(lat - pr.lat0)) - pr.miny) * pr.s];
  const svg = document.createElementNS(NS, "svg"); svg.setAttribute("viewBox", "0 0 " + M.w + " " + M.h); svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Mapa do Brasil com " + unidade + " por estado e cidade");
  const porUF = {}; ests.forEach(e => porUF[e.uf] = e);
  const maxE = Math.max(1, ...ests.map(e => e.v));
  for (const u of M.ufs){
    const p = document.createElementNS(NS, "path"); p.setAttribute("d", u.d); p.setAttribute("class", "uf");
    const e = porUF[u.uf]; const f = e ? 25 + 75 * Math.sqrt(e.v / maxE) : 0;
    p.style.fill = e ? "color-mix(in srgb, var(--accent) " + f.toFixed(0) + "%, var(--line))" : "var(--line)";
    const t = document.createElementNS(NS, "title"); t.textContent = u.nome + (e ? ": " + fmt.format(e.v) + " " + unidade + " em " + e.cidades + (e.cidades > 1 ? " cidades" : " cidade") : ": sem dados");
    p.appendChild(t); svg.appendChild(p);
  }
  const maxC = Math.max(1, ...cids.map(c => c.v));
  for (const c of cids.filter(c => c.lat != null && c.v > 0).sort((a,b) => b.v - a.v)){
    const [x, y] = xy(n(c.lat), n(c.lon));
    const ci = document.createElementNS(NS, "circle"); ci.setAttribute("cx", x.toFixed(1)); ci.setAttribute("cy", y.toFixed(1));
    ci.setAttribute("r", (3 + 13 * Math.sqrt(c.v / maxC)).toFixed(1)); ci.setAttribute("class", "cid");
    const t = document.createElementNS(NS, "title"); t.textContent = c.nome + " (" + c.uf + "): " + fmt.format(c.v) + " " + unidade; ci.appendChild(t); svg.appendChild(ci);
  }
  box.textContent = ""; box.appendChild(svg);
}
function renderMapa(){
  const sel = $("mapaPer"); if (sel.value !== mapaPer) sel.value = mapaPer;
  if (!sel.dataset.ok){ sel.dataset.ok = 1; sel.addEventListener("change", () => { mapaPer = sel.value; store.set("mapaPer", mapaPer); scheduleRender(); }); }
  const {st, P, err} = mapaDados(); const dados = P && !Array.isArray(P) ? P : {};
  const cids = asArr(dados.cidades).filter(c => n(c.views) > 0);
  const ests = asArr(dados.estados_pelas_cidades);
  desenharMapaBR($("mapaBR"), cids.map(c => ({nome:c.city, uf:c.uf, lat:c.lat, lon:c.lon, v:n(c.views)})), ests.map(e => ({uf:e.uf, v:n(e.views), cidades:e.cidades})), "views");
  const tot = cids.reduce((a,c) => a + n(c.views), 0) || 1;
  const vazio = (id, msg) => { $(id).className = ""; $(id).innerHTML = '<div class="empty"></div>'; $(id).firstChild.textContent = msg; };
  if (st === "loading" && !P){ vazio("estados", "Carregando…"); vazio("cidades", "Carregando…"); return; }
  if (st === "error" && !P){ vazio("estados", errCopy(err)); $("cidades").textContent = ""; return; }
  const estItems = ests.map(e => ({label: e.estado, v: n(e.views)}));
  const totE = estItems.reduce((a,x) => a + x.v, 0) || 1;
  estItems.length ? hbars($("estados"), estItems, it => fmt.format(it.v) + " · " + fmt1.format(it.v / totE * 100) + "%") : vazio("estados", "Nenhuma cidade com views suficientes neste período. Tente “Desde o início”.");
  const cidItems = cids.slice(0, 15).map(c => ({label: c.city + (c.uf ? " · " + c.uf : ""), v: n(c.views)}));
  cidItems.length ? hbars($("cidades"), cidItems, it => fmt.format(it.v) + " · " + fmt1.format(it.v / tot * 100) + "%") : $("cidades").textContent = "";
  const semNome = n(dados.cidades_sem_nome_views);
  if (semNome > 0) $("cidades").appendChild(el("p","explain", "Mais " + fmt.format(semNome) + (semNome === 1 ? " view" : " views") + " sem cidade informada pelo YouTube (fora da lista e do mapa)."));
}

// ---------- retenção ----------
let retCache = {}, retSel = null;
function fillRetSelect(){
  const sel = $("retVideo");
  const vids = videosMerged().sort((a,b) => b.views - a.views);
  const cur = retSel || (vids[0] && vids[0].id);
  sel.textContent = "";
  for (const v of vids){ const o = document.createElement("option"); o.value = v.id; o.textContent = v.titulo.slice(0,70) + " (" + fmt.format(v.views) + " views)"; sel.appendChild(o); }
  if (cur) sel.value = cur;
  if (cur && cur !== retSel){ retSel = cur; loadRet(cur); }
  else if (cur) drawRet(cur);
}
async function getRetention(id){
  if (retCache[id]) return retCache[id];
  const j = await api("/api/dados/curva_retencao?video_id=" + encodeURIComponent(id));
  retCache[id] = j.dados; return j.dados;
}
async function loadRet(id){
  $("chartRet").innerHTML = '<div class="empty">Carregando curva…</div>'; $("retNote").textContent = "";
  try { await getRetention(id); if (retSel === id) drawRet(id); }
  catch(e){ if (retSel === id){ $("chartRet").innerHTML = ""; $("retNote").textContent = errCopy(e); } }
}
function drawRet(id){
  const p = retCache[id]; if (!p) return;
  const v = videosMerged().find(x => x.id === id);
  const pts = asArr(p.pontos).map(q => ({x: n(q.elapsedVideoTimeRatio), a: n(q.audienceWatchRatio), rel: n(q.relativeRetentionPerformance)}));
  const drop = p.maior_queda && p.maior_queda.no_ponto != null ? n(p.maior_queda.no_ponto) : null;
  lineChart($("chartRet"), pts, {dur: v ? v.dur : 0, drop});
  if (pts.length){
    const at = (r) => { let b = pts[0]; for (const q of pts) if (Math.abs(q.x-r) < Math.abs(b.x-r)) b = q; return b.a; };
    const sec = v && v.dur ? " (" + fmtDur(drop*v.dur) + ")" : "";
    $("retNote").textContent = "Na metade do vídeo, " + Math.round(at(0.5)*100) + "% do público ainda estava assistindo; no fim, " + Math.round(at(1)*100) + "%." + (drop != null ? " A maior saída de gente foi em " + Math.round(drop*100) + "% do vídeo" + sec + "." : "");
  } else $("retNote").textContent = "O YouTube ainda não tem dados de retenção para este vídeo.";
}

// ---------- recomendações por regra ----------
function buildRecs(){
  const recs = [];
  const vids = videosMerged();
  const ranked = vids.filter(v => v.nota != null).sort((a,b) => b.nota - a.nota);
  if (ranked[0]) recs.push({k:"", tag:"repetir", t:"Faça mais vídeos no estilo de “" + ranked[0].titulo + "”", d:"É o vídeo com a nota mais alta do período (" + ranked[0].nota + "/100): " + fmt.format(ranked[0].views) + " views e " + fmt1.format(ranked[0].pct) + "% assistido. Mesmo tema, mesmo formato, um ângulo novo."});
  if (ranked[1]) recs.push({k:"", tag:"repetir", t:"Segundo melhor: “" + ranked[1].titulo + "”", d:"Nota " + ranked[1].nota + ". Uma continuação ou uma versão “parte 2” costuma aproveitar o mesmo público."});
  const shortsWeak = vids.filter(v => v.short && v.views >= 20 && v.pct < 30);
  if (shortsWeak.length) recs.push({k:"bad", tag:"gancho", t:"Gancho fraco em " + shortsWeak.length + (shortsWeak.length>1?" Shorts":" Short"), d:"“" + shortsWeak.map(v => v.titulo).slice(0,3).join("”, “") + "” ficaram abaixo de 30% assistido. Comece com a resposta ou o número mais chocante logo no primeiro segundo, sem introdução."});
  const shortsGood = vids.filter(v => v.short && v.views >= 15 && v.pct >= 55);
  if (shortsGood.length) recs.push({k:"", tag:"duração", t:"Shorts curtos seguram mais", d:"Os Shorts acima de 55% assistido têm em média " + Math.round(shortsGood.reduce((a,v)=>a+v.dur,0)/shortsGood.length) + "s, contra " + (shortsWeak.length ? Math.round(shortsWeak.reduce((a,v)=>a+v.dur,0)/shortsWeak.length) + "s nos que perderam o público" : "os demais") + ". Corte o que não for essencial."});
  const tipos = asArr(S.data.tipos.rows);
  const sh = tipos.find(t => t.creatorContentType === "shorts"), lg = tipos.find(t => t.creatorContentType === "videoOnDemand");
  if (sh && lg && n(sh.views) > 0){
    recs.push({k:"warn", tag:"formato", t:"Shorts trazem " + fmt.format(n(sh.views)) + " views; vídeos longos, " + fmt.format(n(lg.views)), d:"Os longos rendem mais minutos por view (" + fmt1.format(n(lg.estimatedMinutesWatched)/Math.max(1,n(lg.views))) + " min contra " + fmt1.format(n(sh.estimatedMinutesWatched)/Math.max(1,n(sh.views))) + "). Use os Shorts para atrair e chame para o vídeo longo do mesmo tema na legenda ou no comentário fixado."});
  }
  const f = asArr(S.data.fontes.rows); const totF = f.reduce((a,x)=>a+n(x.views),0);
  const search = f.find(x => x.insightTrafficSourceType === "YT_SEARCH");
  if (totF && search) recs.push({k:"", tag:"busca", t:"A busca já traz " + fmt1.format(n(search.views)/totF*100) + "% das views", d:"Títulos com a pergunta exata que as pessoas digitam (“quanto…”, “como…”, “vale a pena…”) ajudam a aparecer na busca, que traz views por mais tempo que o feed."});
  const shortsSrc = f.find(x => x.insightTrafficSourceType === "SHORTS");
  if (totF && shortsSrc && n(shortsSrc.views)/totF > 0.6) recs.push({k:"warn", tag:"dependência", t:"Mais da metade das views vem do feed de Shorts", d:"O feed muda rápido. Playlists por tema (uma para cada assunto que mais aparece nos seus vídeos) fazem quem chegou por um Short assistir outros vídeos."});
  const sloppy = vids.filter(v => /^[a-zà-ú]/.test(v.titulo) || /\breels\b/i.test(v.titulo));
  if (sloppy.length) recs.push({k:"warn", tag:"títulos", t:sloppy.length + " título" + (sloppy.length>1?"s parecem":" parece") + " rascunho", d:"Ex.: “" + sloppy.slice(0,2).map(v=>v.titulo).join("”, “") + "”. Começar com maiúscula e tirar palavras como “reels” deixa o título com cara de profissional e ajuda o clique."});
  const dupes = {}; vids.forEach(v => { const k = v.titulo.toLowerCase().replace(/#\S+/g,"").replace(/[^a-z0-9à-ú ]/g,"").replace(/\s+/g," ").trim().slice(0,30); (dupes[k] = dupes[k] || []).push(v); });
  const dup = Object.values(dupes).find(a => a.length > 1);
  if (dup) recs.push({k:"warn", tag:"repetido", t:"O mesmo vídeo foi publicado " + dup.length + " vezes", d:"“" + dup[0].titulo + "” aparece repetido. As views se dividem entre as cópias; o melhor é manter uma e testar outro gancho numa versão nova."});
  const d = asArr(S.data.dia.rows).filter(x => n(x.videos) >= 2).sort((a,b) => n(b.mediana_views_7d) - n(a.mediana_views_7d));
  if (d[0]) recs.push({k:"", tag:"agenda", t:"Melhor dia até agora: " + d[0].dia, d:"Mediana de " + fmt.format(n(d[0].mediana_views_7d)) + " views na primeira semana (" + d[0].videos + " vídeos). Ainda são poucos vídeos, então vale testar mais antes de fixar o dia."});
  const diar = asArr(S.data.diarias.rows); const subs = diar.reduce((a,x)=>a+n(x.subscribersGained),0), views = diar.reduce((a,x)=>a+n(x.views),0);
  if (views >= 200 && subs/views*1000 < 2) recs.push({k:"bad", tag:"inscrição", t:"Quase nenhuma view vira inscrito", d:fmt.format(subs) + " inscrito(s) em " + fmt.format(views) + " views. Peça a inscrição dizendo o que a pessoa ganha ao se inscrever (por exemplo, “todo dia um vídeo novo como este”)."});
  return recs;
}
function renderRecs(){
  const el = $("recs"); el.textContent = "";
  const recs = buildRecs();
  if (!recs.length){ el.innerHTML = '<div class="empty">As recomendações aparecem quando os dados carregarem.</div>'; return; }
  for (const r of recs){
    const d = document.createElement("div"); d.className = "rec";
    const c = document.createElement("span"); c.className = "chip tag " + r.k; c.textContent = r.tag;
    const h = document.createElement("h3"); h.textContent = r.t;
    const p = document.createElement("p"); p.textContent = r.d;
    d.append(c,h,p); el.appendChild(d);
  }
}


// ---------- utilidades reaproveitadas ----------
function renderMd(el, text){
  const lines = String(text).split("\n"); el.textContent = "";
  let list = null;
  const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g,"<strong>$1</strong>").replace(/`([^`]+)`/g,"<code>$1</code>");
  for (const raw of lines){
    const line = raw.trimEnd();
    let m;
    if ((m = line.match(/^\s*[-*•]\s+(.*)/)) || (m = line.match(/^\s*\d+[.)]\s+(.*)/))){
      const ordered = /^\s*\d/.test(line);
      if (!list || list.tagName !== (ordered ? "OL" : "UL")){ list = document.createElement(ordered ? "ol" : "ul"); el.appendChild(list); }
      const li = document.createElement("li"); li.innerHTML = inline(m[1]); list.appendChild(li); continue;
    }
    list = null;
    if (!line.trim()) continue;
    if ((m = line.match(/^(#{1,4})\s+(.*)/))){ const h = document.createElement("h3"); h.innerHTML = inline(m[2]); el.appendChild(h); continue; }
    const p = document.createElement("p"); p.innerHTML = inline(line); el.appendChild(p);
  }
}

function waitEvent(el, name, ms){ return new Promise((res, rej) => { const t = setTimeout(() => rej(new Error("timeout")), ms || 8000); el.addEventListener(name, () => { clearTimeout(t); res(); }, {once:true}); el.addEventListener("error", () => { clearTimeout(t); rej(new Error("erro")); }, {once:true}); }); }

async function extractFrames(file, max){
  const url = URL.createObjectURL(file);
  const v = document.createElement("video"); v.muted = true; v.playsInline = true; v.preload = "auto"; v.src = url;
  try{
    await waitEvent(v, "loadedmetadata", 15000);
    const D = v.duration || 0; evDur = Math.round(D);
    const base = [0.3, 1.2, 2.5, 4];
    const rest = [0.25, 0.5, 0.75, 0.95].map(r => r*D);
    const times = [...base.filter(t => t < D), ...rest].filter((t,i,a) => a.findIndex(x => Math.abs(x-t) < 0.8) === i).slice(0, max);
    const out = [];
    const cv = document.createElement("canvas");
    for (const t of times){
      v.currentTime = Math.min(t, Math.max(0, D - 0.05));
      await waitEvent(v, "seeked", 8000);
      const scale = Math.min(1, 720 / Math.max(v.videoWidth, v.videoHeight));
      cv.width = Math.round(v.videoWidth*scale); cv.height = Math.round(v.videoHeight*scale);
      cv.getContext("2d").drawImage(v, 0, 0, cv.width, cv.height);
      const blob = await new Promise(r => cv.toBlob(r, "image/jpeg", 0.82));
      if (blob) out.push({t: Math.round(t*10)/10, blob});
    }
    return out;
  } finally { URL.revokeObjectURL(url); }
}

function el(tag, cls, text){ const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }

function renderEvalResult(box, d, full){
  box.textContent = "";
  const sc = el("div","score");
  sc.append(el("span","big", String(d.nota)), el("span","muted","de 100"));
  const ch = el("span","chip " + (d.nota >= 70 ? "" : d.nota >= 45 ? "warn" : "bad"), d.nota >= 70 ? "pronto para postar" : d.nota >= 45 ? "dá para melhorar" : "rever antes");
  sc.appendChild(ch); box.appendChild(sc);
  box.appendChild(el("p", "explain", "Palpite: " + fmt.format(d.previsao_views_7d) + " views nos 7 primeiros dias · " + d.previsao_pct_assistida + "% assistido em média" + (d.parecido_com ? " · parecido com “" + d.parecido_com + "”" : "")));
  if (d.resumo) box.appendChild(el("p", null, d.resumo));
  if (!full) return;
  const pf = asArr(d.pontos_fortes), mu = asArr(d.mudar), tt = asArr(d.titulos);
  if (pf.length){ box.appendChild(el("h3", null, "O que está bom")); const ul = el("ul"); pf.forEach(p => ul.appendChild(el("li", null, String(p)))); box.appendChild(ul); }
  if (mu.length){ box.appendChild(el("h3", null, "O que mudar")); const ul = el("ul","list"); mu.forEach(m => { const li = el("li","rec"); li.style.gridTemplateColumns = "1fr"; li.append(el("strong", null, m.o_que)); if (m.por_que) li.append(el("p", null, m.por_que)); if (m.como) li.append(el("p", null, "Como: " + m.como)); ul.appendChild(li); }); box.appendChild(ul); }
  if (d.gancho_sugerido){ box.appendChild(el("h3", null, "Gancho sugerido")); box.appendChild(el("p", null, "“" + d.gancho_sugerido + "”")); }
  if (tt.length){ box.appendChild(el("h3", null, "Títulos alternativos")); const ul = el("ul"); tt.forEach(t => ul.appendChild(el("li", null, String(t)))); box.appendChild(ul); }
  box.classList.add("md");
}

function titleSim(a, b){
  const w = (s) => new Set(String(s).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g,"").replace(/#\S+/g,"").split(/[^a-z0-9]+/).filter(x => x.length > 2));
  const A = w(a), B = w(b); if (!A.size || !B.size) return 0;
  let c = 0; A.forEach(x => { if (B.has(x)) c++; }); return c / Math.min(A.size, B.size);
}

async function compressImage(file){
  const url = URL.createObjectURL(file);
  try{
    const img = await new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = url; });
    const cv = document.createElement("canvas");
    for (const [side, q] of [[1920,.85],[1600,.82],[1280,.78],[1024,.72]]){
      const s = Math.min(1, side / Math.max(img.naturalWidth, img.naturalHeight));
      cv.width = Math.round(img.naturalWidth*s); cv.height = Math.round(img.naturalHeight*s);
      const ctx = cv.getContext("2d"); ctx.fillStyle = "#fff"; ctx.fillRect(0,0,cv.width,cv.height); ctx.drawImage(img, 0, 0, cv.width, cv.height);
      const data = cv.toDataURL("image/jpeg", q);
      if (data.length <= 3000000) return data;
    }
    throw new Error("grande");
  } finally { URL.revokeObjectURL(url); }
}


// ---------- Claude (pelo plano de cada um, sem custo extra) ----------
function snapshot(){
  const canal = S.data.canal.rows && !Array.isArray(S.data.canal.rows) ? S.data.canal.rows : null;
  const vids = videosMerged().map(v => ({id:v.id, titulo:v.titulo, publicado:v.publicado, tipo:v.short?"short":"longo", duracao_s:v.dur, views:v.views, pct_assistida:Math.round(v.pct*10)/10, tempo_medio_s:v.durMedia, curtidas:v.curtidas, compart:v.compart, inscritos:v.inscritos, nota:v.nota}));
  return JSON.stringify({
    canal, periodo: (({inicio, fim, rotulo}) => ({inicio, fim, rotulo}))(periodo()), periodo_dias:S.days,
    comparacao: S.data.comp.rows || null,
    videos: vids,
    publicados_recentes: asArr(S.data.videos.rows).map(v => ({id:v.id, titulo:v.titulo, publicado:v.publicado, tipo:v.short?"short":"longo", duracao_s:v.duracao_s, views:v.views, visibilidade:v.visibilidade, agendado_para:v.agendado_para || null})),
    fontes_de_trafego: asArr(S.data.fontes.rows),
    shorts_vs_longos: asArr(S.data.tipos.rows),
    melhor_dia: asArr(S.data.dia.rows),
    publico: S.data.publico.rows || null,
    por_dia: asArr(S.data.diarias.rows).map(d => ({dia:d.day, views:d.views, minutos:d.estimatedMinutesWatched, ganhos:d.subscribersGained, perdidos:d.subscribersLost})),
  });
}
function estilo(level){
  return level === "simples"
    ? "Responda de forma SIMPLES, para quem não é técnico: no máximo 8 linhas ou 5 tópicos curtos, sem jargão (se usar um termo como retenção ou gancho, explique em poucas palavras) e termine com UMA ação concreta para esta semana."
    : "Faça uma ANÁLISE COMPLETA: títulos curtos, tópicos, números do canal justificando cada ponto, padrões entre vídeos (tema, duração, título, tipo) e um plano priorizado no fim.";
}
function igSnapshot(){
  const r = IG.resumo && !Array.isArray(IG.resumo) ? IG.resumo : {};
  return JSON.stringify({conta:{usuario:r.username, nome:r.name, seguidores:r.followers_count, posts:r.media_count, bio:r.biography},
    periodo: (({inicio, fim, rotulo}) => ({inicio, fim, rotulo}))(periodo()), metricas: IG.metricas || null,
    posts: asArr(IG.posts).map(p => ({tipo:p.tipo, publicado:p.publicado, legenda:(p.legenda||"").slice(0,150), alcance:p.alcance, visualizacoes:p.visualizacoes, curtidas:p.curtidas, comentarios:p.comentarios, salvamentos:p.salvamentos, compartilhamentos:p.compartilhamentos, seguiram:p.seguiram, tempo_medio_s:p.tempo_medio_s})),
    publico: IG.publico || null});
}
function promptConector(q, level){
  if (S.plat === "ig") return "Use o conector Youtube MCP (ferramentas ig_*) para olhar a conta do Instagram" + (igInfo().usuario ? " @" + igInfo().usuario : "") + " (período: " + periodo().rotulo + ", de " + periodo().inicio + " a " + periodo().fim + "). Responda em português.\n\n" + q + "\n\n" + estilo(level) + " Quando sugerir posts novos, dê a legenda pronta, o formato (reel, carrossel ou foto) e a primeira frase ou imagem que prende.";
  return "Use o conector Youtube MCP para olhar o canal (período: " + periodo().rotulo + ", de " + periodo().inicio + " a " + periodo().fim + "; e a curva de retenção dos vídeos que precisar). " + canalTexto() + " Responda em português.\n\n" + q + "\n\n" + estilo(level) + " Quando sugerir vídeos novos, dê o título pronto e a primeira frase (o gancho).";
}
function promptComDados(q, level){
  if (S.plat === "ig") return "Você é consultor de crescimento no Instagram. Responda em português.\n" + estilo(level) +
    "\nUse só os números abaixo; não invente métricas. 'alcance' = contas diferentes que viram; 'visualizacoes' contam repetições.\n\nDADOS DA CONTA (JSON, " + periodo().rotulo + "):\n" + igSnapshot() + "\n\nPERGUNTA: " + q;
  return "Você é consultor de crescimento de canais do YouTube. " + canalTexto() + " Responda em português.\n" + estilo(level) +
    "\nUse só os números abaixo; não invente métricas. Impressões e CTR de miniatura não estão disponíveis. 'pct_assistida' é a % média do vídeo assistida; 'nota' vai de 0 a 100 (35% views, 30% % assistida, 20% inscritos por mil views, 15% compartilhamentos por mil views).\n\nDADOS DO CANAL (JSON, " + periodo().rotulo + "):\n" + snapshot() + "\n\nPERGUNTA: " + q;
}
async function copiar(texto, ok){
  try{ await navigator.clipboard.writeText(texto); toast(ok || "Copiado. Cole numa conversa do Claude."); return true; }
  catch(e){
    const ta = document.createElement("textarea"); ta.value = texto; ta.style.position = "fixed"; ta.style.opacity = "0"; document.body.appendChild(ta); ta.select();
    let done = false; try{ done = document.execCommand("copy"); }catch(_){}
    ta.remove(); toast(done ? (ok || "Copiado.") : "Não deu para copiar. Selecione o texto e copie à mão."); return done;
  }
}
function abrirClaude(q, level){
  const p = promptConector(q, level);
  const url = "https://claude.ai/new?q=" + encodeURIComponent(p);
  if (url.length > 7000){ copiar(p, "Pergunta copiada: cole na conversa que abriu."); window.open("https://claude.ai/new", "_blank", "noopener"); return; }
  window.open(url, "_blank", "noopener");
}
function ctaButtons(getQ, level){
  const wrap = el("div","acts");
  const a = el("button","btn primary sm","Abrir no Claude"); a.type = "button"; a.onclick = () => { const q = getQ(); if (q) abrirClaude(q, level()); };
  const b = el("button","btn sm","Copiar com os dados"); b.type = "button"; b.onclick = () => { const q = getQ(); if (q) copiar(promptComDados(q, level())); };
  wrap.append(a, b); return wrap;
}
const SUGGEST = [
  "Analise meus vídeos e me recomende conteúdos próximos aos melhores",
  "Como consigo maior retenção nos meus Shorts?",
  "O que devo mudar no gancho (primeiros 3 segundos) dos vídeos que foram mal?",
  "Me dê 5 títulos para o próximo Short",
  "Explique meus números como se eu nunca tivesse visto o YouTube Studio",
  "Por que tenho views mas quase não ganho inscritos?",
];
const SUGGEST_IG = [
  "Quais posts foram melhor e o que eles têm em comum?",
  "Me dê 5 ideias de reels parecidos com os que mais alcançaram, com legenda pronta",
  "Por que meus posts alcançam gente mas quase ninguém salva ou compartilha?",
  "Qual o melhor formato para mim: reel, carrossel ou foto?",
  "Explique meus números do Instagram como se eu nunca tivesse visto o painel profissional",
  "Como ganhar mais seguidores com o que já funciona?",
];
const PLANO = "Monte um plano de conteúdo para as próximas 2 semanas: (1) os 3 padrões que explicam os melhores vídeos; (2) 5 ideias de vídeos novos próximos aos melhores, cada uma com título pronto, gancho dos primeiros 3 segundos e formato (Short ou longo); (3) o que mudar nos vídeos que perderam o público no começo; (4) melhor dia e frequência sugerida.";
function buildCtas(){
  const lvl = () => S.ans;
  const box = $("suggest"); box.textContent = "";
  $("chatTitulo").textContent = S.plat === "ig" ? "Pergunte ao Claude sobre o Instagram" : "Pergunte ao Claude sobre o canal";
  $("askCta").textContent = "";
  for (const s of (S.plat === "ig" ? SUGGEST_IG : SUGGEST)){ const r = el("div","qrow"); r.append(el("span", null, s), ctaButtons(() => s, lvl)); box.appendChild(r); }
  $("askCta").append(ctaButtons(() => { const q = $("ask").value.trim(); if (!q) toast("Escreva a pergunta primeiro."); return q; }, lvl));
  if (!$("planCta").childElementCount) $("planCta").append(ctaButtons(() => PLANO, () => S.mode === "detalhado" ? "detalhado" : "simples"));
}

// ---------- ANTES DE POSTAR (teste) ----------
let evals = [], evShort = true, frames = [], evDur = 0, delArm = null;
function setFormat(isShort){ evShort = isShort; $("evShort").setAttribute("aria-pressed", String(isShort)); $("evLong").setAttribute("aria-pressed", String(!isShort)); }
$("evShort").onclick = () => setFormat(true);
$("evLong").onclick = () => setFormat(false);
const addDays = (s, d) => { const t = new Date(String(s) + "T12:00:00"); t.setDate(t.getDate() + d); return dateStr(t); };

$("evFile").onchange = async (e) => {
  const f = e.target.files && e.target.files[0];
  frames = []; evDur = 0; $("evThumbs").textContent = ""; $("evSheet").hidden = true;
  if (!f) return;
  $("evFileNote").textContent = "Tirando imagens do vídeo…";
  try{
    frames = await extractFrames(f, 8);
    for (const fr of frames){ const img = document.createElement("img"); img.alt = "Quadro em " + fr.t + "s"; img.src = URL.createObjectURL(fr.blob); img.title = fr.t + "s"; $("evThumbs").appendChild(img); }
    if (evDur) setFormat(evDur <= 180);
    $("evSheet").hidden = !frames.length;
    $("evFileNote").textContent = frames.length + " imagens tiradas · vídeo de " + fmtDur(evDur) + ". O Claude não ouve o áudio: cole a fala abaixo.";
  }catch(err){
    frames = [];
    $("evFileNote").textContent = "O navegador não conseguiu abrir esse arquivo (alguns formatos de celular, como HEVC, não abrem). Dá para avaliar só com título e roteiro; se puder, exporte em MP4 H.264.";
  }
};
async function contactSheet(){
  const imgs = await Promise.all(frames.map(fr => new Promise(res => { const i = new Image(); i.onload = () => res(i); i.src = URL.createObjectURL(fr.blob); })));
  const cols = Math.min(4, imgs.length), rows = Math.ceil(imgs.length / cols);
  const w = 360, h = Math.round(w * imgs[0].naturalHeight / imgs[0].naturalWidth), pad = 8, lab = 26;
  const cv = document.createElement("canvas"); cv.width = cols*(w+pad)+pad; cv.height = rows*(h+lab+pad)+pad;
  const c = cv.getContext("2d"); c.fillStyle = "#111"; c.fillRect(0,0,cv.width,cv.height);
  c.font = "bold 18px sans-serif"; c.fillStyle = "#fff";
  imgs.forEach((im, i) => { const x = pad + (i%cols)*(w+pad), y = pad + Math.floor(i/cols)*(h+lab+pad); c.fillText(frames[i].t + "s", x+4, y+19); c.drawImage(im, x, y+lab, w, h); });
  return new Promise(res => cv.toBlob(res, "image/jpeg", 0.85));
}
$("evSheet").onclick = async () => {
  const b = await contactSheet(); if (!b) return;
  const a = document.createElement("a"); a.href = URL.createObjectURL(b); a.download = "quadros-" + (($("evTitle").value || "video").replace(/[^\wÀ-ú-]+/g,"-").slice(0,40)) + ".jpg";
  document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
};
function calibration(){
  const done = evals.filter(e => e.real7 && n(e.previsao_views_7d) > 0);
  if (!done.length) return {text:"Ainda não há vídeos medidos. Esta é uma das primeiras avaliações: seja conservador nas previsões.", list:[]};
  const list = done.slice(0, 15).map(e => ({titulo:e.titulo, tipo:e.tipo, nota:e.nota, previsto_views_7d:e.previsao_views_7d, real_views_7d:e.real7.views, previsto_pct:e.previsao_pct_assistida, real_pct:e.real7.pct, real_views_28d: e.real28 ? e.real28.views : null}));
  const ratios = done.map(e => n(e.real7.views) / Math.max(1, n(e.previsao_views_7d)));
  const med = ratios.sort((a,b)=>a-b)[Math.floor(ratios.length/2)];
  return {text: "Nas " + done.length + " avaliações já medidas, as views reais ficaram, na mediana, em " + fmt1.format(med*100) + "% do previsto. Ajuste suas previsões levando isso em conta.", list, med};
}
function evalPrompt(){
  const title = $("evTitle").value.trim(), script = $("evScript").value.trim(), cal = calibration();
  return "Você avalia vídeos ANTES de serem publicados num canal de YouTube. " + canalTexto() + " Seja direto e específico, em português do Brasil.\n\n" +
    "VÍDEO A AVALIAR\nFormato: " + (evShort ? "Short" : "vídeo longo") + (evDur ? " · duração " + evDur + "s" : "") + "\nTítulo planejado: " + (title || "(sem título)") + "\nRoteiro/fala:\n" + (script || "(não informado)") + "\n" +
    (frames.length ? "Imagem anexada: quadros do vídeo nos segundos " + frames.map(f => f.t).join(", ") + " (os primeiros mostram o gancho).\n" : "Sem imagens do vídeo.\n") +
    "\nHISTÓRICO DO CANAL (" + periodo().rotulo + "):\n" + snapshot() +
    "\n\nAPRENDIZADO COM AVALIAÇÕES ANTERIORES:\n" + cal.text + (cal.list.length ? "\n" + JSON.stringify(cal.list) : "") +
    "\n\nCompare com os vídeos do histórico (tema, duração, título, % assistida) para prever. Explique o que quiser primeiro e TERMINE com um bloco de código JSON exatamente neste formato:\n" +
    '```json\n{"nota": 0-100, "previsao_views_7d": número, "previsao_pct_assistida": número 0-100, "resumo": "2 frases", "pontos_fortes": ["..."], "mudar": [{"o_que": "...", "por_que": "...", "como": "..."}], "gancho_sugerido": "primeira frase reescrita", "titulos": ["3 opções"], "parecido_com": "título do vídeo do histórico mais parecido"}\n```';
}
$("evCopy").onclick = () => {
  if (!$("evTitle").value.trim() && !$("evScript").value.trim() && !frames.length){ $("evStatus").textContent = "Coloque pelo menos o título, o roteiro ou o arquivo do vídeo."; return; }
  copiar(evalPrompt(), "Pedido copiado. Cole no Claude" + (frames.length ? " e anexe a imagem dos quadros." : "."));
};
function lerJsonDaResposta(t){
  const fences = [...String(t).matchAll(/```(?:json)?\s*([\s\S]*?)```/g)].map(m => m[1]);
  const cands = fences.reverse().concat([String(t).slice(String(t).indexOf("{"), String(t).lastIndexOf("}") + 1)]);
  for (const c of cands){ try{ const j = JSON.parse(c); if (j && typeof j === "object" && "nota" in j) return j; }catch(e){} }
  return null;
}
$("evSave").onclick = async () => {
  const r = lerJsonDaResposta($("evAnswer").value);
  if (!r){ $("evStatus").textContent = "Não achei a avaliação na resposta. Cole a resposta inteira do Claude, incluindo o bloco que começa com { e tem \"nota\"."; return; }
  $("evSave").disabled = true; $("evStatus").textContent = "Salvando…";
  try{
    const item = await api("/api/avaliacoes", {method:"POST", json:{titulo:$("evTitle").value.trim(), tipo: evShort ? "short" : "longo", duracao_s: evDur || null, roteiro:$("evScript").value.trim(), resultado:r}});
    renderEvalResult($("evOut"), item, true);
    $("evStatus").textContent = "Avaliação salva. Depois de postar, vincule ao vídeo em “Previsto x real”.";
    $("evAnswer").value = "";
    await loadEvals();
  }catch(e){ $("evStatus").textContent = errCopy(e); }
  finally{ $("evSave").disabled = false; }
};
async function loadEvals(){
  try{ const j = await api("/api/avaliacoes"); evals = j.itens || []; }catch(e){}
  if (S.tab === "antes") renderHistory();
}
function renderHistory(){
  const box = $("evHistory");
  const cal = calibration();
  $("calibNote").textContent = cal.list.length ? "Mediana: real = " + fmt1.format(cal.med*100) + "% do previsto" : "";
  if (!evals.length){ box.innerHTML = '<div class="empty">Nenhuma avaliação salva ainda.</div>'; return; }
  box.textContent = "";
  const published = asArr(S.data.videos.rows);
  const linked = new Set(evals.map(e => e.video_id).filter(Boolean));
  for (const d of evals){
    const it = el("div","evitem");
    const head = el("div","row");
    const left = el("div"); left.style.minWidth = "0";
    left.append(el("strong","vtitle", d.titulo), el("div","explain", (d.tipo === "short" ? "Short" : "Vídeo longo") + " · avaliado em " + new Date(d.criado_em).toLocaleDateString("pt-BR") + (d.autor ? " por " + d.autor : "")));
    head.append(left, el("span","chip " + (d.nota >= 70 ? "" : d.nota >= 45 ? "warn" : "bad"), "nota " + d.nota));
    it.appendChild(head);
    const cmp = el("div","cmp");
    const cell = (label, val, sub) => { const c = el("div"); c.append(el("span","muted",label), el("b",null,val)); if (sub) c.append(el("span","explain",sub)); return c; };
    cmp.append(cell("Previsto 7 dias", fmt.format(n(d.previsao_views_7d)) + " views", d.previsao_pct_assistida + "% assistido"));
    if (d.real7){
      const r = n(d.real7.views) / Math.max(1, n(d.previsao_views_7d));
      cmp.append(cell("Real 7 dias", fmt.format(n(d.real7.views)) + " views", fmt1.format(n(d.real7.pct)) + "% assistido · " + (r >= 1 ? "+" : "") + fmt1.format((r-1)*100) + "% vs previsto"));
    } else if (d.video_id){
      cmp.append(cell("Real 7 dias", "aguardando", "medição a partir de " + new Date(addDays(d.publicado, 9) + "T12:00:00").toLocaleDateString("pt-BR")));
    }
    if (d.real28) cmp.append(cell("Real 28 dias", fmt.format(n(d.real28.views)) + " views", fmt1.format(n(d.real28.pct)) + "% assistido"));
    it.appendChild(cmp);
    if (!d.video_id){
      const row = el("div","row");
      const sel = document.createElement("select"); sel.setAttribute("aria-label","Vídeo publicado");
      const o0 = el("option", null, "Vincular ao vídeo publicado…"); o0.value = ""; sel.appendChild(o0);
      const cands = published.filter(v => !linked.has(v.id)).map(v => ({v, s:titleSim(d.titulo, v.titulo)})).sort((a,b) => b.s - a.s);
      cands.forEach(({v,s}, i) => { const o = el("option", null, (i === 0 && s >= 0.5 ? "★ " : "") + v.titulo.slice(0,70) + " (" + v.publicado + ")"); o.value = v.id; sel.appendChild(o); });
      if (cands[0] && cands[0].s >= 0.5) sel.value = cands[0].v.id;
      const b = el("button","btn","Vincular"); b.type = "button";
      b.onclick = async () => { if (!sel.value) return; b.disabled = true; try{ await api("/api/avaliacoes/" + d.id, {method:"PATCH", json:{video_id: sel.value}}); await loadEvals(); }catch(e){ b.disabled = false; toast(errCopy(e)); } };
      row.append(sel, b); it.appendChild(row);
    }
    const det = document.createElement("details");
    det.appendChild(el("summary", null, "Ver avaliação completa"));
    const inner = el("div","md"); renderEvalResult(inner, d, true); det.appendChild(inner);
    const del = el("button","btn", delArm === d.id ? "Confirmar exclusão" : "Excluir avaliação"); del.type = "button";
    del.onclick = async () => { if (delArm !== d.id){ delArm = d.id; renderHistory(); return; } delArm = null; try{ await api("/api/avaliacoes/" + d.id, {method:"DELETE"}); await loadEvals(); }catch(e){ toast(errCopy(e)); } };
    det.appendChild(del);
    it.appendChild(det);
    box.appendChild(it);
  }
}

// ---------- RECADOS ----------
let rcMsgs = [], rcMe = null, rcImg = null, rcUnread = false, rcSeen = null, rcDelArm = null, rcKey = "";
async function pickImage(file){
  if (!file || !/^image\//.test(file.type)) { $("rcStatus").textContent = "Só dá para anexar imagens."; return; }
  $("rcStatus").textContent = "Preparando imagem…";
  try{
    rcImg = await compressImage(file);
    const p = $("rcPreview"); p.textContent = "";
    const im = document.createElement("img"); im.src = rcImg; im.alt = "Imagem a enviar";
    const x = el("button","btn","Remover"); x.type = "button"; x.onclick = () => { rcImg = null; p.textContent = ""; };
    p.append(im, x);
    $("rcStatus").textContent = "";
  }catch(e){ rcImg = null; $("rcStatus").textContent = "Não deu para usar essa imagem."; }
}
$("rcFile").onchange = (e) => { pickImage(e.target.files && e.target.files[0]); e.target.value = ""; };
$("rcText").addEventListener("paste", (e) => { const it = [...(e.clipboardData && e.clipboardData.items || [])].find(i => i.type.startsWith("image/")); if (it){ e.preventDefault(); pickImage(it.getAsFile()); } });
$("tab-recados").addEventListener("dragover", (e) => { e.preventDefault(); });
$("tab-recados").addEventListener("drop", (e) => { e.preventDefault(); const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]; if (f) pickImage(f); });
const rcCresce = () => { const t = $("rcText"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 160) + "px"; };
$("rcText").addEventListener("input", rcCresce);
$("rcText").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey){ e.preventDefault(); $("rcForm").requestSubmit(); } });
$("rcForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const texto = $("rcText").value.trim();
  if (!texto && !rcImg) return;
  $("rcSend").disabled = true; $("rcStatus").textContent = "Enviando…";
  try{
    await api("/api/recados", {method:"POST", json:{texto, imagem: rcImg || null}});
    $("rcText").value = ""; rcCresce(); rcImg = null; $("rcPreview").textContent = ""; $("rcStatus").textContent = "";
    await loadRecados();
  }catch(err){ $("rcStatus").textContent = errCopy(err); }
  finally{ $("rcSend").disabled = false; }
});
$("lbClose").onclick = () => { $("lightbox").hidden = true; };
$("lightbox").onclick = (e) => { if (e.target.id === "lightbox") $("lightbox").hidden = true; };
async function loadRecados(){
  try{
    const j = await api("/api/recados");
    rcMsgs = j.itens || []; rcMe = j.eu;
    const last = rcMsgs.length ? rcMsgs[rcMsgs.length-1].id : "";
    if (rcSeen === null) rcSeen = last;
    if (!rcUnread && last !== rcSeen && S.tab !== "recados" && String(rcMsgs[rcMsgs.length-1].autor || "").toLowerCase() !== String(rcMe || "").toLowerCase()){ rcUnread = true; renderTabs(); }
    if (S.tab === "recados"){ rcSeen = last; renderRecados(); }
  }catch(e){}
}
function renderRecados(force){
  const key = rcMsgs.map(m => m.id).join(",") + "|" + rcDelArm;
  if (key === rcKey && !force) return; rcKey = key;
  const box = $("rcList");
  if (!rcMsgs.length){ box.innerHTML = '<div class="empty">Nenhum recado ainda. Mande o primeiro.</div>'; return; }
  box.textContent = "";
  for (const m of rcMsgs){
    const mine = !!rcMe && String(m.autor || "").toLowerCase() === String(rcMe).toLowerCase();
    const w = el("div","rc" + (mine ? " me" : ""));
    const when = m.criado_em ? new Date(m.criado_em).toLocaleString("pt-BR",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"}) : "";
    w.appendChild(el("span","who", (mine ? "Você" : (m.autor || "Alguém")) + " · " + when));
    if (typeof m.imagem === "string" && /^\/api\/recados\/img\/[a-f0-9]{16}\.(jpg|png|webp)$/.test(m.imagem)){
      const im = document.createElement("img"); im.src = m.imagem; im.alt = "Imagem do recado"; im.loading = "lazy";
      im.onclick = () => { $("lbImg").src = m.imagem; $("lightbox").hidden = false; };
      w.appendChild(im);
    }
    if (m.texto) w.appendChild(el("div","bubble", String(m.texto)));
    if (mine){
      const d = el("button","del", rcDelArm === m.id ? "Confirmar exclusão" : "Apagar"); d.type = "button";
      d.onclick = async () => { if (rcDelArm !== m.id){ rcDelArm = m.id; renderRecados(); return; } rcDelArm = null; try{ await api("/api/recados/" + m.id, {method:"DELETE"}); await loadRecados(); }catch(e){ d.textContent = "Não apagou"; } };
      w.appendChild(d);
    }
    box.appendChild(w);
  }
  box.lastElementChild && box.lastElementChild.scrollIntoView({block:"nearest"});
}

// ---------- AGENDAR UPLOAD ----------
let agPendenteAntes = false, agCota = null;
let agItems = [], agConf = null, prog = null, progErr = null;
async function loadProgramados(fresh){
  try{ const j = await api("/api/dados/videos_agendados" + (fresh ? "?fresco=1" : "")); prog = j.dados || []; progErr = null; }
  catch(e){ progErr = e; }
  scheduleRender();
}
const fmtQuando = (iso) => new Date(iso).toLocaleString("pt-BR",{weekday:"short", day:"2-digit", month:"2-digit", hour:"2-digit", minute:"2-digit"});
function faltam(iso){
  const ms = new Date(iso) - Date.now(); if (ms <= 0) return "agora";
  const h = Math.round(ms/3600000); return h < 24 ? "em " + h + "h" : "em " + Math.round(h/24) + " dia" + (Math.round(h/24) > 1 ? "s" : "");
}
function renderProgramados(box, max){
  if (progErr){ box.innerHTML = ""; box.appendChild(el("div","empty", errCopy(progErr))); return; }
  if (prog === null){ box.innerHTML = '<div class="empty">Carregando…</div>'; return; }
  if (!prog.length){ box.innerHTML = '<div class="empty">Nenhum vídeo programado no momento.</div>'; return; }
  box.textContent = "";
  for (const v of prog.slice(0, max || 99)){
    const r = el("div","vrow");
    r.append(el("span","chip neutral", v.short ? "Short" : "Longo"));
    const t = el("div","vtitle");
    const id = safeId(v.id);
    const ttl = el(id ? "a" : "span", null, v.titulo); if (id){ ttl.href = "https://studio.youtube.com/video/" + id + "/edit"; ttl.target = "_blank"; ttl.rel = "noopener"; }
    t.append(ttl, el("div","explain", fmtQuando(v.agendado_para)));
    r.append(t, el("span","chip", faltam(v.agendado_para)));
    box.appendChild(r);
  }
}
const AG_STATUS = {recebendo:["recebendo","warn"], baixando:["baixando do link","warn"], enviando:["enviando ao YouTube","warn"], agendado:["agendado",""], enviado:["enviado",""], erro:["erro","bad"], excluido:["excluído","neutral"]};
async function loadAgenda(){
  try{ const j = await api("/api/agendamentos"); agItems = j.itens || []; agConf = !!j.configurado; agCota = {limite:j.limite, usados:j.usados_hoje, renova:j.renova_em}; }catch(e){ agConf = false; }
  if (S.tab === "agendar" || S.tab === "upload") renderAgenda();
  const pendente = agItems.some(x => x.status === "recebendo" || x.status === "baixando" || x.status === "enviando");
  if (pendente) setTimeout(loadAgenda, 5000);
  else if (agPendenteAntes) loadProgramados(true);  // um envio terminou: atualiza a lista de programados
  agPendenteAntes = pendente;
}
function renderAgenda(){
  renderProgramadosDetalhe($("progList"));
  if (agCota && agCota.limite){
    const cheio = agCota.usados >= agCota.limite;
    const hora = agCota.renova ? new Date(agCota.renova).toLocaleTimeString("pt-BR",{hour:"2-digit",minute:"2-digit"}) : "";
    $("agCota").textContent = "Envios hoje: " + agCota.usados + " de " + agCota.limite + (cheio ? " · limite atingido, libera às " + hora + ". Pelo YouTube Studio dá para enviar sem limite." : " · o contador zera às " + hora + ".");
    $("agCota").classList.toggle("msg-erro", cheio);
    $("agGo").disabled = cheio;
  }
  $("agSetup").hidden = agConf !== false; $("agForm").hidden = !agConf;
  const box = $("agList");
  if (!agItems.length){ box.innerHTML = '<div class="empty">Nenhum envio ainda.</div>'; return; }
  box.textContent = "";
  for (const x of agItems){
    const it = el("div","evitem");
    const [lbl, kind] = AG_STATUS[x.status] || [x.status, "neutral"];
    const head = el("div","row"); head.append(el("strong","vtitle", x.titulo), el("span","chip " + kind, lbl)); it.appendChild(head);
    const quando = x.publicar_em ? "publica em " + new Date(x.publicar_em).toLocaleString("pt-BR",{day:"2-digit",month:"2-digit",year:"numeric",hour:"2-digit",minute:"2-digit"}) : "sem data";
    it.appendChild(el("span","explain", quando + " · " + (x.arquivo || "vídeo") + " · enviado por " + (x.autor || "?")));
    if (x.erro) it.appendChild(el("span","explain", x.erro));
    const acts = el("div","acts");
    if (x.video_id && safeId(x.video_id) && x.status !== "excluido"){
      const a = el("a","btn sm","Abrir no Studio"); a.href = "https://studio.youtube.com/video/" + x.video_id + "/edit"; a.target = "_blank"; a.rel = "noopener"; acts.appendChild(a);
      const ed = el("button","btn sm","Editar"); ed.type = "button"; ed.onclick = () => { gvSel = x.video_id; $("gvDetail").dataset.id = ""; irPara("gerenciar"); };
      acts.appendChild(ed);
      const del = el("button","btn sm perigo","Excluir do YouTube"); del.type = "button";
      del.onclick = async () => {
        if (!del.classList.contains("armado")){ del.classList.add("armado"); del.textContent = "Confirmar exclusão"; return; }
        del.disabled = true;
        try{ await api("/api/gerenciar/" + x.video_id, {method:"DELETE"}); toast("Vídeo excluído do YouTube."); loadAgenda(); loadGerenciar(); loadProgramados(true); }
        catch(e){ toast(errCopy(e)); del.disabled = false; }
      };
      acts.appendChild(del);
    }
    if (["erro","excluido","agendado","enviado"].includes(x.status)){
      const tira = el("button","btn sm","Tirar da lista"); tira.type = "button";
      tira.onclick = async () => { try{ await api("/api/agendamentos/" + x.id, {method:"DELETE"}); loadAgenda(); }catch(e){ toast(errCopy(e)); } };
      acts.appendChild(tira);
    }
    if (acts.childNodes.length) it.appendChild(acts);
    box.appendChild(it);
  }
}
$("agFormEl").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = $("agFile").files && $("agFile").files[0];
  const when = $("agWhen").value;
  if (!f || !when) return;
  if (!/\.(mp4|mov|m4v|webm|mkv|avi|wmv|flv|3gp|mpe?g)$/i.test(f.name) || (f.type && !f.type.startsWith("video/"))){
    statusErro($("agStatus"), "“" + f.name + "” não é um arquivo de vídeo. Escolha um MP4, MOV ou outro formato de vídeo.");
    return;
  }
  const quando = new Date(when);
  if (!(quando > new Date(Date.now() + 15*60000))){ statusErro($("agStatus"), "Escolha um horário pelo menos 15 minutos à frente."); return; }
  const qs = new URLSearchParams({titulo:$("agTitle").value.trim(), descricao:$("agDesc").value, tags:$("agTags").value, publicar_em: quando.toISOString(), arquivo: f.name.slice(0,120)});
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/agendamentos?" + qs);
  xhr.setRequestHeader("X-Painel","1");
  xhr.setRequestHeader("Content-Type", f.type && f.type.startsWith("video/") ? f.type : "video/mp4");
  $("agProg").hidden = false; $("agGo").disabled = true; statusErro($("agStatus"), ""); $("agStatus").textContent = "Enviando para o servidor…";
  xhr.upload.onprogress = (ev) => { if (ev.lengthComputable) $("agProg").firstElementChild.style.width = (ev.loaded/ev.total*100).toFixed(1) + "%"; };
  xhr.onload = () => {
    $("agGo").disabled = false; $("agProg").hidden = true;
    let j = null; try{ j = JSON.parse(xhr.responseText); }catch(_){}
    if (xhr.status === 200){ $("agStatus").textContent = "Recebido. O painel está mandando para o YouTube; acompanhe ao lado."; $("agFormEl").reset(); loadAgenda(); }
    else { statusErro($("agStatus"), (j && j.erro) || ("Erro " + xhr.status)); if (xhr.status === 401) showLogin(); }
  };
  xhr.onerror = () => { $("agGo").disabled = false; $("agProg").hidden = true; statusErro($("agStatus"), "O envio caiu. Tente de novo."); };
  xhr.send(f);
});


// ---------- conferência e avaliação dos programados ----------
const DIAS_SEMANA = ["domingo","segunda","terça","quarta","quinta","sexta","sábado"];
function dataLocal(iso){ const d = new Date(iso); return dateStr(new Date(d.getTime() - d.getTimezoneOffset()*60000)); }
function conferirDia(v){
  const dia = DIAS_SEMANA[new Date(v.agendado_para).getDay()];
  const tab = asArr(S.data.dia.rows);
  const conf = tab.filter(r => n(r.videos) >= 2).sort((a,b) => n(b.mediana_views_7d) - n(a.mediana_views_7d));
  const best = conf[0], row = tab.find(r => r.dia === dia);
  const fb = (r) => r.dia + " (mediana " + fmt1.format(n(r.mediana_views_7d)) + " views na 1ª semana, " + r.videos + " vídeos)";
  let kind = "neutral", texto;
  if (!tab.length) texto = "Ainda não há histórico de dias para comparar.";
  else if (!row || n(row.videos) < 2) texto = "Poucos vídeos postados na " + dia + " para saber se é bom dia." + (best ? " Melhor dia até agora: " + fb(best) + "." : "");
  else if (best && row.dia === best.dia){ kind = "ok"; texto = "Bom dia: " + fb(row) + " é o melhor do canal até agora."; }
  else if (best && n(row.mediana_views_7d) <= n(best.mediana_views_7d) * 0.5){ kind = "bad"; texto = dia[0].toUpperCase() + dia.slice(1) + " rende pouco: " + fb(row) + ", contra " + fb(best) + ". Vale mover para " + best.dia + "."; }
  else { kind = "warn"; texto = dia[0].toUpperCase() + dia.slice(1) + " é razoável: " + fb(row) + ". O melhor até agora é " + fb(best) + "."; }
  const mesmo = (prog || []).filter(o => o.id !== v.id && dataLocal(o.agendado_para) === dataLocal(v.agendado_para));
  if (mesmo.length){ texto += " Outro vídeo programado no mesmo dia: “" + mesmo[0].titulo + "”."; if (kind === "ok" || kind === "neutral") kind = "warn"; }
  return {kind, texto, dia};
}
function preNota(v){
  const itens = [];
  const t = String(v.titulo || "");
  let pt = 0; const obsT = [];
  if (t.length >= 25 && t.length <= 70) pt += 10; else { pt += 4; obsT.push(t.length < 25 ? "título curto" : "título longo"); }
  if (/^[a-zà-ú]/.test(t) || /\breels\b/i.test(t)) obsT.push("parece rascunho (minúscula ou “reels”)"); else pt += 8;
  if (/\d|\?/.test(t)) pt += 7; else { pt += 3; obsT.push("sem número nem pergunta"); }
  itens.push({nome:"Título", pts:pt, max:25, obs: obsT.length ? obsT.join(", ") : "claro e direto"});
  const vids = videosMerged();
  if (v.short){
    const bons = vids.filter(x => x.short && x.views >= 15 && x.pct >= 55);
    if (bons.length){
      const g = bons.reduce((a,x) => a + x.dur, 0) / bons.length;
      const p = Math.round(25 * Math.max(0, 1 - Math.abs(v.duracao_s - g) / g));
      itens.push({nome:"Duração", pts:p, max:25, obs:"este tem " + v.duracao_s + "s; os Shorts que mais seguram têm ~" + Math.round(g) + "s"});
    } else itens.push({nome:"Duração", pts:15, max:25, obs:"ainda sem Shorts bons para comparar"});
  } else itens.push({nome:"Duração", pts:15, max:25, obs:"poucos vídeos longos para comparar"});
  const top = vids.filter(x => x.nota != null).sort((a,b) => b.nota - a.nota).slice(0, 3);
  let sim = 0, par = null; top.forEach(x => { const s = titleSim(t, x.titulo); if (s > sim){ sim = s; par = x; } });
  itens.push({nome:"Tema", pts:Math.round(25 * Math.min(1, sim * 1.5)), max:25, obs: par && sim > 0 ? "parecido com “" + par.titulo + "”" : "tema diferente dos melhores vídeos"});
  const cd = conferirDia(v);
  itens.push({nome:"Dia", pts:{ok:25, neutral:15, warn:15, bad:5}[cd.kind], max:25, obs: cd.dia});
  return {total: itens.reduce((a,i) => a + i.pts, 0), itens};
}
function avalDoVideo(id){ return evals.filter(e => e.video_id === id).sort((a,b) => b.criado_em.localeCompare(a.criado_em))[0] || null; }
function progPrompt(lista){
  const cal = calibration();
  const itens = lista.map(v => ({id:v.id, titulo:v.titulo, formato: v.short ? "Short" : "vídeo longo", duracao_s:v.duracao_s, descricao:v.descricao || "", tags:v.tags || [], vai_ao_ar: fmtQuando(v.agendado_para), conferencia_do_dia: conferirDia(v).texto}));
  return "Você avalia vídeos JÁ PROGRAMADOS (ainda não publicados) de um canal de YouTube. " + canalTexto() + " Seja direto e específico, em português do Brasil. Você não vê o vídeo: avalie pelo título, descrição, tags, formato, duração e data, comparando com o histórico do canal.\n\n" +
    "VÍDEOS PROGRAMADOS:\n" + JSON.stringify(itens) +
    "\n\nHISTÓRICO DO CANAL (" + periodo().rotulo + "):\n" + snapshot() +
    "\n\nAPRENDIZADO COM AVALIAÇÕES ANTERIORES:\n" + cal.text + (cal.list.length ? "\n" + JSON.stringify(cal.list) : "") +
    "\n\nPara cada vídeo: dê a nota, preveja o resultado, diga o que mudar ainda antes de ir ao ar (título, descrição, data) e se a data é boa. Explique o que quiser primeiro e TERMINE com um bloco de código JSON com um ARRAY, um objeto por vídeo, exatamente neste formato:\n" +
    '```json\n[{"id": "id do vídeo", "nota": 0-100, "previsao_views_7d": número, "previsao_pct_assistida": número 0-100, "resumo": "2 frases", "pontos_fortes": ["..."], "mudar": [{"o_que": "...", "por_que": "...", "como": "..."}], "gancho_sugerido": "", "titulos": ["3 opções"], "parecido_com": "título do vídeo do histórico mais parecido"}]\n```';
}
function lerAvaliacoes(t){
  const s = String(t);
  const cands = [...s.matchAll(/```(?:json)?\s*([\s\S]*?)```/g)].map(m => m[1]).reverse();
  const a = s.indexOf("["), b = s.lastIndexOf("]"); if (a >= 0 && b > a) cands.push(s.slice(a, b + 1));
  const c = s.indexOf("{"), d = s.lastIndexOf("}"); if (c >= 0 && d > c) cands.push(s.slice(c, d + 1));
  for (const x of cands){ try{ const j = JSON.parse(x); const arr = Array.isArray(j) ? j : [j]; const ok = arr.filter(o => o && typeof o === "object" && "nota" in o); if (ok.length) return ok; }catch(e){} }
  return [];
}
function abrirColagem(){ $("progPaste").hidden = false; }
$("progAll").onclick = () => { if (!prog || !prog.length) return; copiar(progPrompt(prog), "Pedido copiado com " + prog.length + " vídeo(s). Cole no Claude e traga a resposta de volta aqui."); abrirColagem(); };
$("progSave").onclick = async () => {
  const lista = lerAvaliacoes($("progAnswer").value);
  if (!lista.length){ $("progStatus").textContent = "Não achei as avaliações na resposta. Cole a resposta inteira, incluindo o bloco com [ … ]."; return; }
  $("progSave").disabled = true; let salvos = 0, ign = 0;
  for (const r of lista){
    const v = (prog || []).find(x => x.id === r.id) || ((prog || []).length === 1 && lista.length === 1 ? prog[0] : null);
    if (!v){ ign++; continue; }
    try{
      await api("/api/avaliacoes", {method:"POST", json:{titulo:v.titulo, tipo: v.short ? "short" : "longo", duracao_s: v.duracao_s, roteiro: v.descricao || "", resultado: r, video_id: v.id, publicado: dataLocal(v.agendado_para)}});
      salvos++;
    }catch(e){ ign++; }
  }
  $("progSave").disabled = false;
  $("progStatus").textContent = salvos + " avaliação(ões) salva(s)" + (ign ? "; " + ign + " não bateram com nenhum vídeo programado." : ".");
  if (salvos){ $("progAnswer").value = ""; await loadEvals(); renderAgenda(); }
};
const progAbertos = new Set();
const DATA_ROTULO = {ok:"dia bom", warn:"dia ok", bad:"dia fraco", neutral:"dia ?"};
function renderProgramadosDetalhe(box){
  $("progActs").hidden = !(prog && prog.length);
  if (progErr || prog === null || !prog.length){ renderProgramados(box); return; }
  box.textContent = "";
  for (const v of prog){
    const pn = preNota(v), av = avalDoVideo(v.id), cd = conferirDia(v);
    const det = document.createElement("details"); det.className = "evitem pg";
    det.open = progAbertos.has(v.id);
    det.addEventListener("toggle", () => { det.open ? progAbertos.add(v.id) : progAbertos.delete(v.id); });
    // linha compacta
    const sum = document.createElement("summary"); sum.className = "pg-sum";
    const left = el("div","pg-txt");
    left.append(el("strong","pg-tit", v.titulo), el("span","explain", (v.short ? "Short" : "Longo") + " · " + fmtQuando(v.agendado_para) + " · " + faltam(v.agendado_para)));
    const chips = el("div","pg-chips");
    chips.append(el("span","chip " + (pn.total >= 70 ? "" : pn.total >= 50 ? "warn" : "bad"), "pré " + pn.total));
    if (av) chips.append(el("span","chip " + (av.nota >= 70 ? "" : av.nota >= 45 ? "warn" : "bad"), "Claude " + av.nota));
    chips.append(el("span","chip " + (cd.kind === "ok" ? "" : cd.kind), DATA_ROTULO[cd.kind]));
    sum.append(left, chips); det.appendChild(sum);
    // detalhes ao expandir
    const corpo = el("div","pg-body");
    corpo.appendChild(el("p","explain", (v.short ? "Short" : "Vídeo longo") + " de " + fmtDur(v.duracao_s) + " · vai ao ar " + fmtQuando(v.agendado_para)));
    const dl = el("div","pg-line"); dl.append(el("strong", null, "Data: "), document.createTextNode(cd.texto)); corpo.appendChild(dl);
    corpo.appendChild(el("strong", null, "Pré-nota " + pn.total + "/100"));
    const ul = el("ul"); pn.itens.forEach(x => ul.appendChild(el("li", null, x.nome + ": " + x.pts + "/" + x.max + " — " + x.obs))); corpo.appendChild(ul);
    if (av){ const inner = el("div","md"); renderEvalResult(inner, av, true); corpo.appendChild(inner); }
    const acts = el("div","acts");
    const b = el("button","btn sm", av ? "Reavaliar no Claude" : "Avaliar no Claude"); b.type = "button";
    b.onclick = () => { copiar(progPrompt([v]), "Pedido copiado. Cole no Claude e traga a resposta de volta aqui."); abrirColagem(); };
    acts.appendChild(b);
    const id = safeId(v.id);
    if (id){ const a = el("a","btn sm","Abrir no Studio"); a.href = "https://studio.youtube.com/video/" + id + "/edit"; a.target = "_blank"; a.rel = "noopener"; acts.appendChild(a); }
    corpo.appendChild(acts);
    det.appendChild(corpo);
    box.appendChild(det);
  }
}


// ---------- COMENTÁRIOS ----------
const cmRascunho = {};
let cms = null, cmErr = null, cmSel = null, cmFiltro = "todos", cmVid = "", cmDelArm = null, podeComentar = false, canalId = null;
async function loadComentarios(fresh){
  try{ const j = await api("/api/dados/comentarios_recentes?limite=300" + (fresh ? "&fresco=1" : "")); cms = j.dados || []; cmErr = null; }
  catch(e){ cmErr = e; }
  if (S.tab === "comentarios") renderComentarios();
}
const quandoCurto = (iso) => { const d = new Date(iso), m = (Date.now() - d) / 60000; return m < 1 ? "agora" : m < 60 ? Math.floor(m) + " min" : m < 1440 ? Math.floor(m/60) + "h" : m < 43200 ? Math.floor(m/1440) + "d" : d.toLocaleDateString("pt-BR"); };
function fotoAutor(url){ const i = document.createElement("img"); i.alt = ""; i.loading = "lazy"; i.referrerPolicy = "no-referrer"; if (typeof url === "string" && url.startsWith("https://")) i.src = url; return i; }
const emAnalise = (c) => c.moderacao === "em_analise" || c.moderacao === "possivel_spam";
function cmFiltrados(){
  return (cms || []).filter(c => (!cmVid || c.video_id === cmVid) && (
    cmFiltro === "todos" ? true :
    cmFiltro === "analise" ? emAnalise(c) :
    (!emAnalise(c) && !c.do_canal && !c.respondido_pelo_canal)));
}
function renderComentarios(){
  const cn = S.data.canal.rows; if (cn && !Array.isArray(cn) && cn.id) canalId = cn.id;
  const list = $("cmList");
  if (cmErr){ list.textContent = ""; list.appendChild(el("div","empty", errCopy(cmErr))); return; }
  if (cms === null){ list.innerHTML = '<div class="empty">Carregando comentários…</div>'; return; }
  // contagem por vídeo no filtro
  const cont = {}; const tit = {};
  cms.forEach(c => { cont[c.video_id] = (cont[c.video_id] || 0) + 1 + n(c.respostas_total); tit[c.video_id] = c.video_titulo || c.video_id; });
  const sel = $("cmVideo"), atual = cmVid; sel.textContent = "";
  const o0 = el("option", null, "Todos os vídeos (" + cms.length + ")"); o0.value = ""; sel.appendChild(o0);
  Object.keys(cont).sort((a,b) => cont[b] - cont[a]).forEach(id => { const o = el("option", null, String(tit[id]).slice(0,60) + " (" + cont[id] + ")"); o.value = id; sel.appendChild(o); });
  sel.value = atual;
  const semResp = cms.filter(c => !emAnalise(c) && !c.do_canal && !c.respondido_pelo_canal).length;
  const nAnalise = cms.filter(emAnalise).length;
  $("cmAnalise").textContent = "Em análise" + (nAnalise ? " (" + nAnalise + ")" : "");
  $("cmResumo").textContent = cms.length ? cms.length + " conversas recentes · " + semResp + " sem resposta do canal" + (nAnalise ? " · " + nAnalise + " esperando aprovação" : "") + (podeComentar ? "" : " · para responder e apagar daqui, libere a permissão de escrita (README, seção E)") : "";
  const itens = cmFiltrados();
  list.textContent = "";
  if (!itens.length){ list.appendChild(el("div","empty", cms.length ? "Nenhum comentário neste filtro." : "Nenhum comentário ainda.")); }
  for (const c of itens){
    const b = el("button","cm-item"); b.type = "button"; b.setAttribute("aria-current", String(cmSel === c.id));
    const h = el("div","cm-head"); h.append(fotoAutor(c.autor_foto), el("strong", null, c.autor || "?"), el("span","muted", "· " + quandoCurto(c.publicado)));
    if (c.moderacao === "em_analise") h.appendChild(el("span","chip bad","em análise"));
    else if (c.moderacao === "possivel_spam") h.appendChild(el("span","chip bad","possível spam"));
    else if (!c.do_canal && !c.respondido_pelo_canal) h.appendChild(el("span","chip warn","sem resposta"));
    else if (c.respondido_pelo_canal) h.appendChild(el("span","chip","respondido"));
    b.append(h, el("div","cm-text", c.texto), el("div","cm-vid", "▶ " + (c.video_titulo || c.video_id) + (c.respostas_total ? " · " + c.respostas_total + " resposta" + (c.respostas_total > 1 ? "s" : "") : "")));
    b.onclick = () => { cmSel = c.id; cmDelArm = null; renderComentarios(); };
    list.appendChild(b);
  }
  renderCmDetalhe();
}
function renderCmDetalhe(){
  const box = $("cmDetail");
  const c = (cms || []).find(x => x.id === cmSel);
  if (!c){ box.className = "card cm-detail vazio"; box.innerHTML = '<div class="empty">Escolha um comentário para ver o vídeo e a conversa.</div>'; return; }
  box.className = "card cm-detail"; box.textContent = "";
  const top = el("div","row"); top.append(el("span","eyebrow","Comentário"));
  const fechar = el("button","btn sm cm-close","Fechar"); fechar.type = "button"; fechar.onclick = () => { cmSel = null; renderComentarios(); };
  top.appendChild(fechar); box.appendChild(top);
  // vídeo relacionado
  const id = safeId(c.video_id);
  const vv = videosMerged().find(x => x.id === c.video_id), vl = asArr(S.data.videos.rows).find(x => x.id === c.video_id);
  const vb = el("div","cm-video");
  const th = document.createElement("img"); th.alt = ""; if (id) th.src = "https://i.ytimg.com/vi/" + id + "/mqdefault.jpg";
  const info = el("div"); info.style.minWidth = "0"; info.style.display = "flex"; info.style.flexDirection = "column"; info.style.gap = "4px";
  info.appendChild(el("strong","vtitle", c.video_titulo || c.video_id));
  const stats = [];
  if (vl) stats.push(fmt.format(n(vl.views)) + " views no total", (vl.short ? "Short" : "vídeo longo"));
  if (vv) stats.push(fmt1.format(vv.pct) + "% assistido no período");
  const totalCm = (cms || []).filter(x => x.video_id === c.video_id).reduce((a,x) => a + 1 + n(x.respostas_total), 0);
  stats.push(totalCm + " comentário(s) recentes");
  info.appendChild(el("span","explain", stats.join(" · ")));
  if (id){
    const links = el("div","acts");
    const a1 = el("a","btn sm","Abrir no YouTube"); a1.href = "https://www.youtube.com/watch?v=" + id + "&lc=" + encodeURIComponent(c.id); a1.target = "_blank"; a1.rel = "noopener";
    const a2 = el("a","btn sm","Studio"); a2.href = "https://studio.youtube.com/video/" + id + "/comments"; a2.target = "_blank"; a2.rel = "noopener";
    const a3 = el("button","btn sm","Ver todos deste vídeo"); a3.type = "button"; a3.onclick = () => { cmVid = c.video_id; renderComentarios(); };
    links.append(a1, a2, a3); info.appendChild(links);
  }
  vb.append(th, info); box.appendChild(vb);
  // conversa
  const thr = el("div","cm-thread");
  const bloco = (x, reply) => {
    const d = el("div","cm-c" + (reply ? " reply" : "") + (canalId && x.autor_canal_id === canalId ? " canal" : ""));
    const h = el("div","cm-head"); h.append(fotoAutor(x.autor_foto), el("strong", null, x.autor || "?"), el("span","muted", "· " + new Date(x.publicado).toLocaleString("pt-BR",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"})));
    d.append(h, el("div","cm-text", x.texto));
    const acts = el("div","cm-acts"); acts.appendChild(el("span","muted", "♥ " + n(x.curtidas)));
    if (podeComentar){
      const doCanal = !!(canalId && x.autor_canal_id === canalId);
      const del = el("button", null, cmDelArm === x.id ? "Confirmar: " + (doCanal ? "apagar de vez" : "ocultar do vídeo") : (doCanal ? "Apagar" : "Ocultar"));
      del.type = "button";
      del.onclick = async () => {
        if (cmDelArm !== x.id){ cmDelArm = x.id; renderCmDetalhe(); return; }
        cmDelArm = null; del.disabled = true;
        try{ await api("/api/comentarios/remover", {method:"POST", json:{id:x.id, do_canal:doCanal}}); toast(doCanal ? "Comentário apagado." : "Comentário ocultado."); if (!reply) cmSel = null; await loadComentarios(true); }
        catch(e){ toast(errCopy(e)); del.disabled = false; }
      };
      acts.appendChild(del);
    }
    d.appendChild(acts); return d;
  };
  if (emAnalise(c)){
    const aviso = el("div","banner bad");
    aviso.appendChild(el("span", null, c.moderacao === "possivel_spam"
      ? "O YouTube marcou este comentário como possível spam. Só o autor está vendo ele no vídeo."
      : "Este comentário está esperando aprovação. Só o autor está vendo ele no vídeo."));
    if (podeComentar){
      const ac = el("div","acts");
      for (const [acao, rot, cls] of [["aprovar","Aprovar","btn primary sm"],["rejeitar","Rejeitar","btn sm"]]){
        const b = el("button", cls, rot); b.type = "button";
        b.onclick = async () => {
          b.disabled = true;
          try{ await api("/api/comentarios/moderar", {method:"POST", json:{id:c.id, acao}}); toast(acao === "aprovar" ? "Comentário aprovado: agora aparece para todos." : "Comentário rejeitado."); if (acao === "rejeitar") cmSel = null; await loadComentarios(true); }
          catch(e){ toast(errCopy(e)); b.disabled = false; }
        };
        ac.appendChild(b);
      }
      aviso.appendChild(ac);
    }
    box.appendChild(aviso);
  }
  thr.appendChild(bloco(c, false));
  asArr(c.respostas).forEach(r => thr.appendChild(bloco(r, true)));
  if (n(c.respostas_total) > asArr(c.respostas).length) thr.appendChild(el("span","explain", "Há mais respostas: veja todas no YouTube."));
  box.appendChild(thr);
  // responder
  const ta = document.createElement("textarea"); ta.rows = 3; ta.maxLength = 9000; ta.placeholder = "Escreva a resposta do canal"; ta.value = cmRascunho[c.id] || ""; ta.oninput = () => { cmRascunho[c.id] = ta.value; };
  ta.style.cssText = "border:1px solid var(--line);border-radius:10px;padding:9px 11px;background:var(--bg);color:var(--ink);font:inherit;min-width:0;width:100%";
  const acts = el("div","acts");
  const sug = el("button","btn sm","Sugerir resposta no Claude"); sug.type = "button";
  sug.onclick = () => abrirClaude("Sugira 3 respostas curtas, simpáticas e úteis (estilo do canal, em português) para este comentário no vídeo “" + (c.video_titulo || "") + "”:\n\n“" + c.texto.slice(0, 1500) + "”" + (asArr(c.respostas).length ? "\n\nRespostas já feitas: " + asArr(c.respostas).map(r => r.autor + ": " + r.texto).join(" | ").slice(0, 1500) : "") + "\n\nSe a pergunta for técnica, responda certo mas sem prometer nada que dependa do caso de cada um.", "simples");
  if (podeComentar && c.pode_responder !== false){
    const env = el("button","btn primary sm","Responder"); env.type = "button";
    env.onclick = async () => {
      const t = ta.value.trim(); if (!t) return;
      env.disabled = true;
      try{ await api("/api/comentarios/responder", {method:"POST", json:{parent_id:c.id, texto:t}}); toast("Resposta publicada."); delete cmRascunho[c.id]; await loadComentarios(true); }
      catch(e){ toast(errCopy(e)); env.disabled = false; }
    };
    acts.append(env, sug); box.append(ta, acts);
  } else {
    acts.appendChild(sug);
    if (id){ const a = el("a","btn sm","Responder no YouTube"); a.href = "https://www.youtube.com/watch?v=" + id + "&lc=" + encodeURIComponent(c.id); a.target = "_blank"; a.rel = "noopener"; acts.appendChild(a); }
    box.appendChild(acts);
    if (!podeComentar) box.appendChild(el("p","explain","Para responder e apagar direto daqui, falta liberar a permissão de escrita na VPS (README, seção E)."));
  }
}
function cmSetFiltro(f){
  cmFiltro = f;
  [["cmTodos","todos"],["cmSem","sem"],["cmAnalise","analise"]].forEach(([id, v]) => $(id).setAttribute("aria-pressed", String(v === f)));
  renderComentarios();
}
$("cmTodos").onclick = () => cmSetFiltro("todos");
$("cmSem").onclick = () => cmSetFiltro("sem");
$("cmAnalise").onclick = () => cmSetFiltro("analise");
$("cmVideo").onchange = (e) => { cmVid = e.target.value; renderComentarios(); };

// ---------- caixas de arquivo ----------
function tamanhoArquivo(b){ return b >= 1073741824 ? fmt1.format(b/1073741824) + " GB" : b >= 1048576 ? fmt1.format(b/1048576) + " MB" : Math.max(1, Math.round(b/1024)) + " KB"; }
const RE_EXT_VIDEO = /\.(mp4|mov|m4v|webm|mkv|avi|wmv|flv|3gp|mpe?g)$/i;
function arquivoValido(inp, f){
  if (!f) return null;
  const ac = inp.accept || "";
  if (ac.startsWith("video")) return RE_EXT_VIDEO.test(f.name) && (!f.type || f.type.startsWith("video/")) ? null : "não é um vídeo · escolha um MP4, MOV ou WebM";
  if (ac.startsWith("image")) return /^image\/(jpeg|png)$/.test(f.type) && f.size <= 2*1024*1024 ? null : (f.size > 2*1024*1024 ? "imagem maior que 2 MB" : "não é JPG nem PNG");
  return null;
}
function prepararDrop(lb){
  const inp = lb.querySelector("input[type=file]"), strong = lb.querySelector("strong"), sub = lb.querySelector(".drop-tx span");
  const txt0 = strong.textContent, sub0 = sub.textContent;
  const mostrar = () => {
    const f = inp.files && inp.files[0];
    const erro = arquivoValido(inp, f);
    lb.classList.toggle("tem", !!f && !erro);
    lb.classList.toggle("erro", !!erro);
    inp.setCustomValidity(erro ? "Arquivo inválido: " + erro : "");
    strong.textContent = f ? f.name : txt0;
    sub.textContent = f ? (erro ? "Este arquivo " + erro : tamanhoArquivo(f.size) + " · clique para trocar") : sub0;
  };
  inp.addEventListener("change", mostrar);
  lb.addEventListener("dragenter", () => lb.classList.add("over"));
  lb.addEventListener("dragleave", () => lb.classList.remove("over"));
  lb.addEventListener("drop", () => lb.classList.remove("over"));
  inp.form && inp.form.addEventListener("reset", () => setTimeout(mostrar, 0));
}
document.querySelectorAll("label.drop").forEach(prepararDrop);
function statusErro(elm, msg){ elm.textContent = msg; elm.classList.toggle("msg-erro", !!msg); }


// ---------- MEUS VÍDEOS (gerenciador) ----------
let gv = null, gvErr = null, gvSel = null, gvPode = false, gvDelArm = null;
const VIS = {public:["Público",""], unlisted:["Não listado","neutral"], private:["Privado","neutral"]};
const gvProgramado = (v) => v.visibilidade === "private" && v.agendado_para && new Date(v.agendado_para) > new Date();
function gvSituacao(v){
  if (v.processamento === "failed" || v.processamento === "rejected") return ["Com problema","bad"];
  if (gvProgramado(v)) return ["Programado " + new Date(v.agendado_para).toLocaleString("pt-BR",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"}),"warn"];
  return VIS[v.visibilidade] || [v.visibilidade || "?","neutral"];
}
const gvSalvos = {};
async function loadGerenciar(){
  try{
    const j = await api("/api/gerenciar"); gv = j.itens || []; gvPode = !!j.pode_editar; gvErr = null;
    for (const v of gv){ const s = gvSalvos[v.id]; if (s && s.ate > Date.now()) Object.assign(v, s.dados); }
  }
  catch(e){ gvErr = e; }
  if (S.tab === "gerenciar") renderGerenciar();
}
function gvFiltrados(){
  const q = $("gvBusca").value.trim().toLowerCase(), f = $("gvFiltro").value;
  return (gv || []).filter(v => {
    if (q && !v.titulo.toLowerCase().includes(q)) return false;
    if (!f) return true;
    if (f === "agendado") return gvProgramado(v);
    if (f === "falha") return v.processamento === "failed" || v.processamento === "rejected";
    if (f === "private") return v.visibilidade === "private" && !gvProgramado(v);
    return v.visibilidade === f;
  });
}
function renderGerenciar(){
  const list = $("gvList");
  if (gvErr){ list.textContent = ""; list.appendChild(el("div","empty", errCopy(gvErr))); return; }
  if (gv === null){ list.innerHTML = '<div class="empty">Carregando vídeos…</div>'; return; }
  const cont = (pred) => gv.filter(pred).length;
  $("gvResumo").textContent = gv.length + " vídeos · " + cont(v => v.visibilidade === "public") + " públicos · " + cont(gvProgramado) + " programados" +
    (gvPode ? "" : " · para editar e excluir daqui, falta a permissão de escrita (README, seção E)");
  const itens = gvFiltrados(); list.textContent = "";
  if (!itens.length) list.appendChild(el("div","empty","Nenhum vídeo neste filtro."));
  for (const v of itens){
    const b = el("button","cm-item gv-item"); b.type = "button"; b.setAttribute("aria-current", String(gvSel === v.id));
    const im = document.createElement("img"); im.alt = ""; im.loading = "lazy"; if (typeof v.miniatura === "string" && v.miniatura.startsWith("https://")) im.src = v.miniatura;
    const meta = el("div","gv-meta");
    const [rot, kind] = gvSituacao(v);
    const linha = el("div","acts"); linha.append(el("span","chip " + kind, rot), el("span","chip neutral", v.short ? "Short" : "Longo"));
    meta.append(el("strong", null, v.titulo), linha, el("span","explain", fmt.format(v.views) + " views · " + fmt.format(v.comentarios) + " coment. · " + (v.publicado ? new Date(v.publicado).toLocaleDateString("pt-BR") : "")));
    b.append(im, meta);
    b.onclick = () => { gvSel = v.id; gvDelArm = null; $("gvDetail").dataset.id = ""; renderGerenciar(); };
    list.appendChild(b);
  }
  renderGvDetalhe();
}
function campo(rotulo, controle, contador){
  const w = el("label","field"); w.append(el("span","eyebrow", rotulo), controle);
  if (contador){ const c = el("span","gv-cont"); const at = () => { c.textContent = controle.value.length + "/" + contador; }; controle.addEventListener("input", at); at(); w.appendChild(c); }
  return w;
}
function localInput(iso){ const d = new Date(iso); return new Date(d.getTime() - d.getTimezoneOffset()*60000).toISOString().slice(0,16); }
function renderGvDetalhe(){
  const box = $("gvDetail");
  const v = (gv || []).find(x => x.id === gvSel);
  if (!v){ box.className = "card cm-detail vazio"; box.dataset.id = ""; box.innerHTML = '<div class="empty">Escolha um vídeo para editar.</div>'; return; }
  if (box.dataset.id === v.id) return; // já está aberto: não apaga o que está sendo digitado
  box.dataset.id = v.id;
  box.className = "card cm-detail"; box.textContent = "";
  const top = el("div","row"); top.append(el("span","eyebrow","Editar vídeo"));
  const fechar = el("button","btn sm cm-close","Fechar"); fechar.type = "button"; fechar.onclick = () => { gvSel = null; renderGerenciar(); };
  top.appendChild(fechar); box.appendChild(top);
  const id = safeId(v.id);
  const cab = el("div","cm-video");
  const im = document.createElement("img"); im.className = "gv-mini"; im.alt = ""; if (typeof v.miniatura === "string" && v.miniatura.startsWith("https://")) im.src = v.miniatura;
  const info = el("div"); info.style.cssText = "display:flex;flex-direction:column;gap:4px;min-width:0";
  const [rot, kind] = gvSituacao(v);
  const chipS = el("div","acts"); chipS.appendChild(el("span","chip " + kind, rot));
  info.append(chipS, el("span","explain", (v.short ? "Short" : "Vídeo longo") + " · " + fmtDur(v.duracao_s) + " · " + fmt.format(v.views) + " views · " + fmt.format(v.curtidas) + " curtidas · " + fmt.format(v.comentarios || 0) + " comentários"));
  if (v.motivo_falha) info.appendChild(el("span","explain","Problema informado pelo YouTube: " + v.motivo_falha));
  if (id){
    const links = el("div","acts");
    const a1 = el("a","btn sm","Ver no YouTube"); a1.href = "https://www.youtube.com/watch?v=" + id; a1.target = "_blank"; a1.rel = "noopener";
    const a2 = el("a","btn sm","Studio"); a2.href = "https://studio.youtube.com/video/" + id + "/edit"; a2.target = "_blank"; a2.rel = "noopener";
    links.append(a1, a2); info.appendChild(links);
  }
  cab.append(im, info); box.appendChild(cab);

  const form = el("form","gv-form");
  const tTitulo = document.createElement("input"); tTitulo.type = "text"; tTitulo.maxLength = 100; tTitulo.value = v.titulo; tTitulo.required = true;
  const tDesc = document.createElement("textarea"); tDesc.rows = 6; tDesc.maxLength = 5000; tDesc.value = v.descricao || "";
  const tTags = document.createElement("input"); tTags.type = "hidden"; tTags.value = (v.tags || []).join(", ");
  const sVis = document.createElement("select");
  const ag = gvProgramado(v);
  [["public","Público"],["unlisted","Não listado"],["private","Privado"],["agendado","Programar publicação"]].forEach(([val, r]) => { const o = el("option", null, r); o.value = val; sVis.appendChild(o); });
  sVis.value = ag ? "agendado" : (v.visibilidade || "private");
  const tQuando = document.createElement("input"); tQuando.type = "datetime-local"; if (ag) tQuando.value = localInput(v.agendado_para);
  const cQuando = campo("Publicar em (horário de Brasília)", tQuando);
  const mostraQuando = () => { cQuando.hidden = sVis.value !== "agendado"; };
  sVis.onchange = mostraQuando; mostraQuando();
  const cTags = el("div","field"); cTags.append(el("span","eyebrow","Tags"), tTags);
  form.append(campo("Título", tTitulo, 100), campo("Descrição", tDesc, 5000), cTags, campo("Visibilidade", sVis), cQuando);
  criarTags(tTags);
  if (v.visibilidade !== "private") form.appendChild(el("p","explain","Para programar, o vídeo precisa estar privado e ainda não ter ido ao ar. Um vídeo que já foi publicado não pode ser programado de novo."));
  const st = el("span","explain");
  const salvar = el("button","btn primary","Salvar alterações"); salvar.type = "submit"; salvar.disabled = !gvPode;
  const linhaS = el("div","row"); linhaS.append(st, salvar); form.appendChild(linhaS);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const corpo = {titulo: tTitulo.value.trim(), descricao: tDesc.value, tags: tTags.value.split(",").map(x => x.trim()).filter(Boolean), visibilidade: sVis.value};
    if (sVis.value === "agendado"){
      if (!tQuando.value){ st.textContent = "Escolha a data e a hora."; return; }
      corpo.publicar_em = new Date(tQuando.value).toISOString();
    }
    salvar.disabled = true; st.textContent = "Salvando no YouTube…";
    try{
      const r = await api("/api/gerenciar/" + v.id + "/editar", {method:"POST", json:corpo});
      gvSalvos[v.id] = {dados: r.salvo || {}, ate: Date.now() + 120000};  // o YouTube demora a refletir: mantém o que foi salvo
      Object.assign(v, r.salvo || {});
      toast("Vídeo atualizado. " + (corpo.tags.length ? corpo.tags.length + " tag(s) salvas." : ""));
      box.dataset.id = ""; renderGerenciar(); loadProgramados(true);
      setTimeout(loadGerenciar, 15000);
    }
    catch(err){ st.textContent = errCopy(err); salvar.disabled = false; }
  });
  box.appendChild(form);

  // miniatura
  const mini = el("div","field"); mini.appendChild(el("span","eyebrow","Miniatura"));
  const lb = el("label","drop"); const inp = document.createElement("input"); inp.type = "file"; inp.accept = "image/jpeg,image/png"; inp.className = "drop-in";
  const tx = el("span","drop-tx"); tx.append(el("strong", null, "Trocar miniatura"), el("span", null, "JPG ou PNG até 2 MB · ideal 1280×720"));
  lb.append(inp, el("span","drop-ic","🖼"), tx); mini.appendChild(lb); prepararDrop(lb);
  const stM = el("span","explain"); mini.appendChild(stM);
  inp.onchange = async () => {
    const f = inp.files && inp.files[0]; if (!f) return;
    if (arquivoValido(inp, f)){ statusErro(stM, "Use um JPG ou PNG de até 2 MB."); return; }
    statusErro(stM, "");
    if (!gvPode){ stM.textContent = "Falta a permissão de escrita (README, seção E)."; return; }
    stM.textContent = "Enviando miniatura…";
    try{
      await api("/api/gerenciar/" + v.id + "/miniatura", {method:"POST", body:f, headers:{"Content-Type": f.type}});
      stM.textContent = "Miniatura trocada. O YouTube pode levar alguns minutos para mostrar a nova."; loadGerenciar();
    }catch(err){ stM.textContent = errCopy(err) + (/verif|forbidden|403/i.test(err.message || "") ? " Miniatura personalizada exige o canal verificado por telefone no YouTube." : ""); }
  };
  box.appendChild(mini);

  // excluir
  const per = el("div","gv-perigo");
  const del = el("button","btn perigo","Excluir vídeo"); del.type = "button"; del.disabled = !gvPode;
  const aviso = el("span","explain","Some do canal para sempre.");
  del.onclick = async () => {
    if (gvDelArm !== v.id){ gvDelArm = v.id; del.textContent = "Confirmar: excluir para sempre"; del.classList.add("armado"); aviso.textContent = "Não tem volta: views, comentários e o link somem."; return; }
    gvDelArm = null; del.disabled = true;
    try{ await api("/api/gerenciar/" + v.id, {method:"DELETE"}); toast("Vídeo excluído."); gvSel = null; await loadGerenciar(); loadProgramados(true); loadAgenda(); }
    catch(err){ toast(errCopy(err)); del.disabled = false; }
  };
  per.append(del, aviso);
  box.appendChild(per);
}
$("gvBusca").addEventListener("input", () => renderGerenciar());
$("gvFiltro").addEventListener("change", () => renderGerenciar());


// ---------- campo de tags em pílulas ----------
// Liga um <input> (que guarda o valor "a, b, c") a uma caixa de pílulas: vírgula ou Enter vira pílula,
// Backspace no vazio apaga a última, colar "a, b, c" vira várias. O YouTube aceita até ~500 caracteres de tags.
function criarTags(guarda){
  const caixa = el("div","tags"), entrada = document.createElement("input");
  entrada.type = "text"; entrada.placeholder = "digite e aperte vírgula"; entrada.setAttribute("aria-label","Nova tag"); entrada.maxLength = 60;
  const info = el("div","tags-info"); const dica = el("span", null, "Vírgula ou Enter separa · clique no × para tirar"), cont = el("span");
  info.append(dica, cont);
  let lista = [];
  const limpar = (t) => String(t).replace(/[<>]/g, "").trim().replace(/^#/, "");
  const salvar = () => { guarda.value = lista.join(", "); const n = lista.reduce((a, t) => a + t.length + (t.includes(" ") ? 2 : 0), 0) + Math.max(0, lista.length - 1); cont.textContent = lista.length + " tags · " + n + "/500"; info.classList.toggle("erro", n > 500); };
  const desenhar = () => {
    caixa.querySelectorAll(".tag").forEach(x => x.remove());
    lista.forEach((t, i) => {
      const p = el("span","tag"); p.appendChild(el("span", null, t));
      const x = el("button", null, "×"); x.type = "button"; x.setAttribute("aria-label","Tirar a tag " + t);
      x.onclick = (e) => { e.preventDefault(); lista.splice(i, 1); desenhar(); salvar(); entrada.focus(); };
      p.appendChild(x); caixa.insertBefore(p, entrada);
    });
  };
  const adicionar = (texto) => {
    for (const parte of String(texto).split(",")){
      const t = limpar(parte);
      if (t && !lista.some(x => x.toLowerCase() === t.toLowerCase())) lista.push(t.slice(0, 60));
    }
    desenhar(); salvar();
  };
  const definir = (texto) => { lista = []; adicionar(texto || ""); };
  entrada.addEventListener("keydown", (e) => {
    if (e.key === "," || e.key === "Enter"){ e.preventDefault(); if (entrada.value.trim()){ adicionar(entrada.value); entrada.value = ""; } }
    else if (e.key === "Backspace" && !entrada.value && lista.length){ lista.pop(); desenhar(); salvar(); }
  });
  entrada.addEventListener("input", () => { if (entrada.value.includes(",")){ adicionar(entrada.value); entrada.value = ""; } });
  caixa.addEventListener("click", (e) => { if (e.target === caixa) entrada.focus(); });
  caixa.appendChild(entrada);
  definir(guarda.value);
  const wrap = el("div"); wrap.style.cssText = "display:flex;flex-direction:column;gap:4px"; wrap.append(caixa, info);
  guarda.type = "hidden";
  guarda.insertAdjacentElement("afterend", wrap);
  // antes de enviar o formulário, o que ficou digitado sem vírgula também vira tag
  if (guarda.form){
    guarda.form.addEventListener("submit", () => { if (entrada.value.trim()){ adicionar(entrada.value); entrada.value = ""; } }, true);
    guarda.form.addEventListener("reset", () => setTimeout(() => definir(""), 0));
  }
  return {definir};
}
criarTags($("agTags"));


// ---------- retenção: comparar vários vídeos + média do canal ----------
const CORES_RET = ["var(--accent)","var(--chart2)","var(--amber)","var(--bad)","#9b7bd8","#d07bb0"];
let retModo = "um", retCmpSel = null, retMedia = true;
function setRetModo(m){
  retModo = m; $("retModoUm").setAttribute("aria-pressed", String(m === "um")); $("retModoCmp").setAttribute("aria-pressed", String(m === "cmp"));
  $("retUm").hidden = m !== "um"; $("retCmp").hidden = m !== "cmp";
  if (m === "cmp") renderCmp(); else fillRetSelect();
}
$("retModoUm").onclick = () => setRetModo("um");
$("retModoCmp").onclick = () => setRetModo("cmp");
const curvaPts = (p) => asArr(p && p.pontos).map(q => ({x: n(q.elapsedVideoTimeRatio), a: n(q.audienceWatchRatio)}));
function valorEm(pts, r){ if (!pts.length) return null; let b = pts[0]; for (const q of pts) if (Math.abs(q.x - r) < Math.abs(b.x - r)) b = q; return b.a; }
let cmpGen = 0;
async function renderCmp(){
  const vids = videosMerged().filter(v => v.views >= 10).sort((a,b) => b.views - a.views).slice(0, 12);
  if (retCmpSel === null) retCmpSel = vids.slice(0, 3).map(v => v.id);
  retCmpSel = retCmpSel.filter(id => vids.some(v => v.id === id));
  // botões de escolha
  const box = $("retEscolha"); box.textContent = "";
  const bm = el("button"); bm.type = "button"; bm.setAttribute("aria-pressed", String(retMedia));
  const dm = el("span","ret-dot"); dm.style.background = retMedia ? "var(--ink)" : "var(--line)"; bm.append(dm, el("span", null, "Média do canal"));
  bm.onclick = () => { retMedia = !retMedia; renderCmp(); }; box.appendChild(bm);
  vids.forEach(v => {
    const i = retCmpSel.indexOf(v.id), on = i >= 0;
    const b = el("button"); b.type = "button"; b.setAttribute("aria-pressed", String(on)); b.title = v.titulo;
    const d = el("span","ret-dot"); if (on) d.style.background = CORES_RET[i % CORES_RET.length]; b.style.color = on ? CORES_RET[i % CORES_RET.length] : "";
    b.append(d, el("span", null, v.titulo));
    b.onclick = () => {
      if (on) retCmpSel = retCmpSel.filter(x => x !== v.id);
      else if (retCmpSel.length >= 6){ toast("Dá para comparar até 6 vídeos por vez."); return; }
      else retCmpSel.push(v.id);
      renderCmp();
    };
    box.appendChild(b);
  });
  if (!vids.length){ $("chartCmp").innerHTML = '<div class="empty">Ainda não há vídeos com views suficientes no período.</div>'; return; }
  // busca as curvas (as escolhidas e, para a média, as dos vídeos da lista)
  const gen = ++cmpGen;
  const precisa = [...new Set([...retCmpSel, ...(retMedia ? vids.map(v => v.id) : [])])];
  if (precisa.some(id => !retCache[id])) $("chartCmp").innerHTML = '<div class="empty">Carregando curvas…</div>';
  await Promise.all(precisa.map(id => getRetention(id).catch(() => null)));
  if (gen !== cmpGen || retModo !== "cmp") return;
  const series = [];
  if (retMedia){
    const curvas = vids.map(v => ({pts: curvaPts(retCache[v.id]), peso: v.views})).filter(c => c.pts.length);
    if (curvas.length){
      const pts = [];
      for (let r = 0; r <= 1.0001; r += 0.02){
        let soma = 0, peso = 0;
        for (const c of curvas){ const val = valorEm(c.pts, r); if (val != null){ soma += val * c.peso; peso += c.peso; } }
        if (peso) pts.push({x: r, a: soma / peso});
      }
      series.push({nome: "Média do canal (" + curvas.length + " vídeos, ponderada por views)", cor: "var(--ink)", pts, media: true});
    }
  }
  retCmpSel.forEach((id, i) => { const v = vids.find(x => x.id === id), pts = curvaPts(retCache[id]); if (v && pts.length) series.push({nome: v.titulo, cor: CORES_RET[i % CORES_RET.length], pts}); });
  multiLineChart($("chartCmp"), series);
  const leg = $("retLeg"); leg.textContent = "";
  series.forEach(s => { const sp = el("span"); const i = el("i", s.media ? "media" : null); if (!s.media) i.style.background = s.cor; sp.append(i, document.createTextNode(s.nome)); leg.appendChild(sp); });
  // resumo em palavras
  const vs = series.filter(s => !s.media);
  if (vs.length){
    const fim = vs.map(s => ({nome: s.nome, meio: valorEm(s.pts, 0.5), fim: valorEm(s.pts, 1), tres: valorEm(s.pts, 0.1)}));
    const melhor = [...fim].sort((a,b) => b.fim - a.fim)[0], pior = [...fim].sort((a,b) => a.tres - b.tres)[0];
    const med = series.find(s => s.media);
    $("cmpNote").textContent = "Quem mais segura até o fim: “" + melhor.nome + "” (" + Math.round(melhor.fim*100) + "% chegam ao final). " +
      (fim.length > 1 ? "Quem mais perde no começo: “" + pior.nome + "” (" + Math.round(pior.tres*100) + "% ainda assistindo aos 10% do vídeo). " : "") +
      (med ? "Na média do canal, " + Math.round(valorEm(med.pts, 0.5)*100) + "% chegam na metade e " + Math.round(valorEm(med.pts, 1)*100) + "% no fim." : "");
  } else $("cmpNote").textContent = "Escolha vídeos acima para comparar.";
}
function multiLineChart(elm, series){
  const W = Math.max(260, elm.clientWidth || 600), H = 260, L = 40, R = 10, T = 12, B = 26;
  if (!series.length){ elm.innerHTML = '<div class="empty">Escolha vídeos para comparar.</div>'; return; }
  const iw = W-L-R, ih = H-T-B;
  const eixo = eixoRetencao(series.flatMap(s => s.pts.map(p => p.a))), maxY = eixo.max;
  const X = (r) => L + r*iw, Y = (v) => T + ih - (v/maxY)*ih;
  let s = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Comparação de retenção">`;
  for (const t of eixo.marcas){ s += `<line x1="${L}" x2="${W-R}" y1="${Y(t)}" y2="${Y(t)}" stroke="var(--line)"/><text x="${L-6}" y="${Y(t)+3}" text-anchor="end">${Math.round(t*100)}%</text>`; }
  for (const t of [0, 0.25, 0.5, 0.75, 1]) s += `<text x="${X(t)}" y="${H-8}" text-anchor="middle">${t*100}%</text>`;
  for (const se of series){
    const d = se.pts.map((p,i) => (i?"L":"M") + X(p.x).toFixed(1) + " " + Y(p.a).toFixed(1)).join(" ");
    s += `<path d="${d}" fill="none" stroke="${se.cor}" stroke-width="${se.media ? 2.5 : 2}" ${se.media ? 'stroke-dasharray="6 4" opacity=".85"' : ""}/>`;
  }
  s += `<line class="cur" x1="0" x2="0" y1="${T}" y2="${T+ih}" stroke="var(--muted)" stroke-dasharray="2 3" visibility="hidden"/></svg><div class="tip" hidden></div>`;
  elm.innerHTML = s;
  const svg = elm.querySelector("svg"), tip = elm.querySelector(".tip"), cur = svg.querySelector(".cur");
  svg.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect(); const px = (ev.clientX - r.left) * (W / r.width);
    const rx = Math.min(1, Math.max(0, (px - L)/iw));
    cur.setAttribute("x1", X(rx)); cur.setAttribute("x2", X(rx)); cur.setAttribute("visibility","visible");
    tip.textContent = Math.round(rx*100) + "% do vídeo · " + series.map(se => (se.media ? "média" : se.nome.slice(0, 22)) + ": " + Math.round(valorEm(se.pts, rx)*100) + "%").join(" · ");
    tip.hidden = false; tip.style.whiteSpace = "normal"; tip.style.maxWidth = "320px";
    tip.style.left = Math.min(Math.max(X(rx)*(r.width/W), 160), r.width-160) + "px"; tip.style.top = "84px";
  });
  svg.addEventListener("mouseleave", () => { tip.hidden = true; cur.setAttribute("visibility","hidden"); });
}
$("cmpAsk").onclick = () => {
  const nomes = retCmpSel.map(id => (videosMerged().find(v => v.id === id) || {}).titulo).filter(Boolean);
  if (!nomes.length){ toast("Escolha pelo menos um vídeo."); return; }
  abrirClaude("Compare a retenção destes vídeos usando a ferramenta curva_retencao: " + nomes.map(t => "“" + t + "”").join(", ") + ". Onde cada um perde o público, o que os que seguram melhor têm em comum (gancho, ritmo, duração) e o que mudar nos próximos.", S.mode === "detalhado" ? "detalhado" : "simples");
};

// ---------- render principal ----------
// Rodapé: só nas páginas de números, e com a fonte certa (YouTube ou Instagram)
const FOOT_YT = "Dados: YouTube Analytics do canal, atualizados a cada 10 minutos. Impressões e CTR de miniatura só aparecem no YouTube Studio.";
const FOOT_IG = "Dados: Instagram (API da Meta) da conta profissional conectada. Alcance e público podem levar até 48 horas para aparecer.";
function renderFoot(){
  const f = $("foot"); if (!f) return;
  const yt = ["geral","videos","audiencia","retencao","recs"].includes(S.tab), ig = ["ig_geral","ig_posts","ig_publico"].includes(S.tab);
  f.style.display = (S.plat === "ig" ? ig : yt) ? "" : "none";
  f.textContent = S.plat === "ig" ? FOOT_IG : FOOT_YT;
}
function render(){
  renderTabs(); renderBanner(); setUpdated(); renderFoot();
  if (S.tab === "geral"){ renderGeral(); $("nextCard").hidden = !(prog && prog.length); if (prog && prog.length) renderProgramados($("nextList"), 3); }
  if (S.tab === "videos") renderVideos();
  if (S.tab === "audiencia") renderAudiencia();
  if (S.tab === "retencao"){ if (retModo === "cmp") renderCmp(); else fillRetSelect(); }
  if (S.tab === "recs") renderRecs();
  if (S.tab === "antes") renderHistory();
  if (S.tab === "recados"){ rcUnread = false; rcSeen = rcMsgs.length ? rcMsgs[rcMsgs.length-1].id : rcSeen; renderRecados(); }
  if (S.tab === "agendar" || S.tab === "upload") renderAgenda();
  if (S.tab === "comentarios" && !document.querySelector("#cmDetail textarea:focus")) renderComentarios();
  if (S.tab === "gerenciar") renderGerenciar();
  if (S.tab === "atividade") renderAtividade();
  if (S.tab.startsWith("ig_")) renderInstagram();
  if (S.tab === "suporte") renderSuporte();
}

// ---------- atividade (registro de ações) ----------
let atItens = null, atErr = null, atKey = "";
async function loadAtividade(){
  try{ const j = await api("/api/registro"); atItens = j.itens || []; atErr = null; }
  catch(e){ atErr = e; if (atItens === null) atItens = []; }
  atKey = ""; if (S.tab === "atividade") renderAtividade();
}
function renderAtividade(){
  const box = $("atList");
  const key = (atItens ? atItens.length + "|" + (atItens[0] || {}).em : "null") + "|" + !!atErr;
  if (key === atKey) return; atKey = key;
  if (atErr && !(atItens && atItens.length)){ box.textContent = ""; box.appendChild(el("div","empty", errCopy(atErr))); return; }
  if (atItens === null){ box.innerHTML = '<div class="empty">Carregando…</div>'; return; }
  if (!atItens.length){ box.innerHTML = '<div class="empty">Nada registrado ainda.</div>'; return; }
  box.textContent = "";
  for (const x of atItens){
    const r = el("div","at-row");
    r.appendChild(el("span","at-what", (x.autor || "Alguém") + " " + (x.acao || "")));
    r.appendChild(el("span","at-when", x.em ? new Date(x.em).toLocaleString("pt-BR",{day:"2-digit",month:"2-digit",year:"2-digit",hour:"2-digit",minute:"2-digit"}) : ""));
    if (x.alvo) r.appendChild(el("span","at-alvo", x.alvo));
    box.appendChild(r);
  }
}

// ---------- eventos ----------
function trocarPlataforma(pl){
  if (pl === S.plat) return;
  S.plat = pl; store.set("bc.plat", pl);
  const volta = store.get("bc.tab." + pl, INICIO[pl]);
  buildCtas(); renderGoogle(); marcaPlataforma(); montarFormato();
  irPara(secoes().some(s => abasVisiveis(s).some(a => a[0] === volta)) ? volta : INICIO[pl]);
  window.scrollTo({top:0});
}
document.querySelectorAll("#plat button").forEach(b => { b.onclick = () => trocarPlataforma(b.dataset.plat); });
function marcaPlataforma(){
  if (S.plat === "ig"){ const i = igInfo(); $("channelLine").textContent = "Instagram · " + (i.usuario ? "@" + i.usuario : i.conectado ? "conta conectada" : "não conectado"); }
  else { const c = S.data.canal.rows && !Array.isArray(S.data.canal.rows) ? S.data.canal.rows : null; $("channelLine").textContent = "YouTube · " + (c ? c.canal || "canal" : "carregando canal…"); }
}
$("modeSimple").onclick = () => { S.mode = "simples"; store.set("bc.mode","simples"); render(); };
$("modeDetail").onclick = () => { S.mode = "detalhado"; store.set("bc.mode","detalhado"); render(); };
if (!PER_OK.includes(S.per)) S.per = "28";
$("period").value = S.per;
function mostrarPersonalizado(){
  const on = S.per === "custom" || $("period").value === "custom"; $("periodCustom").hidden = !on; if (!on) return;
  const p = periodo(); $("perIni").value = S.ini || p.inicio; $("perFim").value = S.fimC || p.fim;
  $("perIni").max = $("perFim").max = dateStr(new Date(Date.now() - 86400000));
}
$("formato").onchange = (e) => {
  store.set("bc.fmt." + S.plat, e.target.value); e.target.classList.toggle("filtrando", !!e.target.value);
  if (S.plat === "yt"){ retCache = {}; retSel = null; loadAll(false); } else render();
};
montarFormato();
function trocarPeriodo(){ periodo(); retCache = {}; retSel = null; loadAll(false); }
$("period").onchange = (e) => {
  if (e.target.value === "custom"){ mostrarPersonalizado(); return; } // espera escolher as datas e clicar em Aplicar
  S.per = e.target.value; store.set("bc.per", S.per); mostrarPersonalizado(); trocarPeriodo();
};
$("perOk").onclick = () => {
  const a = $("perIni").value, b = $("perFim").value;
  if (!a || !b || a > b){ toast("Escolha a data inicial antes da final."); return; }
  S.per = "custom"; S.ini = a; S.fimC = b; store.set("bc.per", "custom"); store.set("bc.ini", a); store.set("bc.fim", b); trocarPeriodo();
};
mostrarPersonalizado();
$("refresh").onclick = () => { retCache = {}; loadAll(true); loadEvals(); loadRecados(); loadAgenda(); loadProgramados(true); loadComentarios(true); loadGerenciar(); };
$("retVideo").onchange = (e) => { retSel = e.target.value; loadRet(retSel); };
$("ansSimple").onclick = () => { S.ans = "simples"; $("ansSimple").setAttribute("aria-pressed","true"); $("ansDetail").setAttribute("aria-pressed","false"); };
$("ansDetail").onclick = () => { S.ans = "detalhado"; $("ansSimple").setAttribute("aria-pressed","false"); $("ansDetail").setAttribute("aria-pressed","true"); };
$("retAsk").onclick = () => { const v = videosMerged().find(x => x.id === retSel); if (!v) return; abrirClaude("Analise a retenção do vídeo “" + v.titulo + "” (id " + v.id + ") com a ferramenta curva_retencao. Onde o público sai, por que provavelmente, e o que mudar no gancho e no ritmo?", S.mode === "detalhado" ? "detalhado" : "simples"); };
// No celular a barra de endereço some/volta ao rolar e dispara "resize" só na altura: redesenhar só quando a largura muda
let rz = 0, rzW = window.innerWidth;
window.addEventListener("resize", () => { if (window.innerWidth === rzW) return; rzW = window.innerWidth; clearTimeout(rz); rz = setTimeout(render, 150); });
$("sair").onclick = async () => { try{ await api("/api/sair", {method:"POST", json:{}}); }catch(e){} location.reload(); };

// ---------- entrada ----------
let started = false;
function showLogin(){ $("login").hidden = false; setTimeout(() => $(store.get("bc.nome","") ? "lgSenha" : "lgNome").focus(), 50); }
$("lgNome").value = store.get("bc.nome","");
$("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("lgBtn").disabled = true; $("lgMsg").textContent = "";
  try{
    const j = await api("/api/login", {method:"POST", json:{nome:$("lgNome").value.trim(), senha:$("lgSenha").value}});
    store.set("bc.nome", j.nome); $("lgSenha").value = ""; $("login").hidden = true; start(j);
  }catch(err){ $("lgMsg").textContent = errCopy(err); }
  finally{ $("lgBtn").disabled = false; }
});
function aplicarMarca(painel, canal){
  if (painel){ document.querySelectorAll(".nomePainel").forEach(h => { h.textContent = painel; }); document.title = painel; }
  if (canal) $("lgCanal").textContent = canal;
}
// "WhatsApp 62 98578-4985" ou "(62) 98578-4985" vira link do WhatsApp; e-mail vira mailto
function contatoLinks(c){  // "WhatsApp +55 62 9... · nome@x.com": cada e-mail e telefone vira link
  const f = document.createDocumentFragment(), re = /([\w.+-]+@[\w-]+(?:\.[\w-]+)+)|(\+?\d[\d\s().-]{8,}\d)/g;
  let i = 0, m; c = String(c || "");
  while ((m = re.exec(c))){
    if (m.index > i) f.appendChild(document.createTextNode(c.slice(i, m.index)));
    const a = document.createElement("a"); a.textContent = m[0]; a.target = "_blank"; a.rel = "noopener";
    if (m[1]) a.href = "mailto:" + m[1];
    else { const d = m[2].replace(/\D/g, ""); if (d.length < 10 || d.length > 13){ f.appendChild(document.createTextNode(m[0])); i = re.lastIndex; continue; } a.href = "https://wa.me/" + (d.length <= 11 ? "55" + d : d); }
    f.appendChild(a); i = re.lastIndex;
  }
  if (i < c.length) f.appendChild(document.createTextNode(c.slice(i)));
  return f;
}
function linkContato(c){ return contatoLinks(c); }
function renderTeste(){
  const t = euInfo && euInfo.teste, box = $("testeBox");
  $("opiniaoBtn").hidden = !t;
  if (!t){ box.hidden = true; $("fimBox").hidden = true; return; }
  if (t.acabou){
    $("fimBox").hidden = false;
    if (euInfo.contato){
      const f = $("fimTexto"); f.textContent = "Obrigado por testar! Para continuar usando o painel e o conector do Claude, fale com ";
      f.appendChild(linkContato(euInfo.contato)); f.appendChild(document.createTextNode(". Seus dados ficam guardados."));
    }
    return;
  }
  $("fimBox").hidden = true;
  const ate = new Date(t.ate + "T12:00:00").toLocaleDateString("pt-BR", {day:"2-digit", month:"2-digit"});
  box.hidden = false;
  box.textContent = "";
  box.append(el("strong", "", "Teste grátis: " + (t.dias <= 1 ? "último dia" : "faltam " + t.dias + " dias") + " (até " + ate + "). "),
    document.createTextNode("Conte o que está achando: "));
  const b = el("button", "btn sm", "Dar opinião"); b.type = "button"; b.onclick = abrirOpiniao; box.appendChild(b);
}
// ---------- aparência (tema, cor, texto, espaçamento): guardada no navegador ----------
const APAR = {tema:["bc.tema","theme","auto"], cor:["bc.cor","cor",""], fonte:["bc.fonte","fonte",""], dens:["bc.dens","dens",""]};
function aplicarAparencia(){
  const raiz = document.documentElement;
  for (const [op, [chave, attr, padrao]] of Object.entries(APAR)){
    const v = store.get(chave, padrao);
    if (!v || v === "auto") delete raiz.dataset[attr]; else raiz.dataset[attr] = v;
    document.querySelectorAll('#aparBox [data-op="' + op + '"] button').forEach(b => b.setAttribute("aria-pressed", String(b.dataset.v === (v || padrao))));
  }
}
document.querySelectorAll("#aparBox [data-op] button").forEach(b => {
  b.onclick = () => { const [chave] = APAR[b.parentElement.dataset.op]; store.set(chave, b.dataset.v); aplicarAparencia(); scheduleRender(); };
});
$("aparBtn").onclick = () => { aplicarAparencia(); $("aparBox").hidden = false; setTimeout(() => $("aparFechar").focus(), 30); };
$("aparFechar").onclick = () => { $("aparBox").hidden = true; $("aparBtn").focus(); };
$("aparBox").addEventListener("click", (e) => { if (e.target.id === "aparBox") $("aparBox").hidden = true; });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("aparBox").hidden) $("aparBox").hidden = true; });
$("aparPadrao").onclick = () => { for (const [chave, , padrao] of Object.values(APAR)) store.set(chave, padrao); aplicarAparencia(); scheduleRender(); };
aplicarAparencia();
function abrirOpiniao(){ $("opNota").value = ""; $("opTexto").value = ""; $("opMsg").textContent = ""; $("opiniaoBox").hidden = false; setTimeout(() => $("opNota").focus(), 50); }
$("opiniaoBtn").onclick = abrirOpiniao;
$("fimOpiniao").onclick = abrirOpiniao;
$("opFechar").onclick = () => { $("opiniaoBox").hidden = true; };
$("fimSair").onclick = () => $("sair").click();
$("opiniaoForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("opBtn").disabled = true; $("opMsg").textContent = "";
  try{
    await api("/api/opiniao", {method:"POST", json:{nota: $("opNota").value === "" ? null : Number($("opNota").value), texto: $("opTexto").value.trim(), aba: S.tab}});
    $("opiniaoBox").hidden = true; toast("Obrigado! Sua opinião foi enviada.");
  }catch(err){ $("opMsg").textContent = errCopy(err); }
  finally{ $("opBtn").disabled = false; }
});
function renderGoogle(){
  const g = euInfo && euInfo.google; if (!g) return;
  $("conectarBox").hidden = !!g.conectado || !g.pode_conectar || S.plat === "ig";
  $("gReconectar").hidden = !g.pode_conectar;
  let t;
  if (!g.conectado) t = "Nenhum canal conectado ainda.";
  else if (!g.pelo_site) t = "Canal conectado pela instalação na VPS (arquivo .env).";
  else t = "Canal: " + (g.canal || "?") + ". Conectado por " + (g.autor || "alguém") + (g.em ? " em " + new Date(g.em).toLocaleDateString("pt-BR") : "") + ".";
  if (g.conectado && !g.escrita) t += " Sem permissão de escrita: enviar, editar e responder comentários ficam desligados. Conecte de novo e marque todas as permissões.";
  $("gInfo").textContent = t;
}
(() => {
  const r = new URLSearchParams(location.search).get("google");
  if (!r) return;
  const msg = {ok:"Canal conectado!", cancelado:"Conexão cancelada.", erro:"Não deu para conectar. Tente de novo.",
    sem_token:"O Google não mandou a autorização completa. Tire o acesso do app em myaccount.google.com/permissions e conecte de novo.",
    faltou_permissao:"Faltou marcar as permissões de leitura do YouTube. Conecte de novo e marque todas.",
    sem_canal:"Essa conta Google não tem canal do YouTube. Entre com a conta dona do canal."}[r];
  history.replaceState(null, "", location.pathname);
  if (msg) setTimeout(() => toast(msg), 300);
})();
api("/api/publico").then(j => aplicarMarca(j.painel, j.canal), () => {});
function abrirSenha(){
  const proprio = !!(euInfo && euInfo.senha_propria);
  $("sbQuem").textContent = euInfo ? euInfo.nome : "Minha senha";
  $("sbTitulo").textContent = proprio ? "Trocar minha senha" : "Criar senha própria";
  $("sbExplica").textContent = proprio
    ? "Ao trocar, você sai dos outros aparelhos e entra de novo com a senha nova."
    : "Hoje você entra com a senha comum do painel. Com uma senha só sua, ninguém mais consegue entrar com o seu nome, e a senha comum deixa de valer para você.";
  $("sbAtualRot").textContent = proprio ? "Senha atual" : "Senha comum do painel";
  ["sbAtual","sbNova","sbNova2"].forEach(i => { $(i).value = ""; }); $("sbMsg").textContent = "";
  $("senhaBox").hidden = false; setTimeout(() => $("sbAtual").focus(), 50);
}
$("who").onclick = abrirSenha;
$("sbFechar").onclick = () => { $("senhaBox").hidden = true; };
$("senhaForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if ($("sbNova").value !== $("sbNova2").value){ $("sbMsg").textContent = "As duas senhas novas não são iguais."; return; }
  $("sbBtn").disabled = true; $("sbMsg").textContent = "";
  try{
    await api("/api/senha", {method:"POST", json:{atual:$("sbAtual").value, nova:$("sbNova").value}});
    if (euInfo) euInfo.senha_propria = true;
    $("senhaBox").hidden = true; marcarWho(); toast("Senha salva. Use ela da próxima vez que entrar.");
    if (S.tab === "atividade") loadAtividade();
  }catch(err){ $("sbMsg").textContent = errCopy(err); }
  finally{ $("sbBtn").disabled = false; }
});
function marcarWho(){
  if (!euInfo) return;
  $("who").textContent = euInfo.senha_propria ? "Trocar minha senha" : "Criar uma senha só minha";
  $("avatarLetra").textContent = (String(euInfo.nome || "?").trim().charAt(0) || "?").toUpperCase();
  $("avatarBtn").title = euInfo.nome || "Minha conta";
  $("contaNome").textContent = euInfo.nome || "";
  $("contaPainel").textContent = euInfo.painel || "";
}
// ---------- menu lateral (gaveta no celular) e menu da conta ----------
function fecharMenu(){ $("side").classList.remove("aberto"); $("sideFundo").hidden = true; $("menuBtn").setAttribute("aria-expanded","false"); }
$("menuBtn").onclick = () => { $("side").classList.add("aberto"); $("sideFundo").hidden = false; $("menuBtn").setAttribute("aria-expanded","true"); const b = $("tabs").querySelector('[aria-current="page"]') || $("sideFechar"); setTimeout(() => b.focus(), 50); };
$("sideFechar").onclick = fecharMenu; $("sideFundo").onclick = fecharMenu;
function fecharConta(){ $("contaMenu").hidden = true; $("avatarBtn").setAttribute("aria-expanded","false"); }
$("avatarBtn").onclick = (e) => { e.stopPropagation(); const abre = $("contaMenu").hidden; $("contaMenu").hidden = !abre; $("avatarBtn").setAttribute("aria-expanded", String(abre)); if (abre){ const b = $("contaMenu").querySelector("button:not([hidden])"); if (b) b.focus(); } };
$("contaMenu").addEventListener("click", (e) => { if (e.target.closest("button")) fecharConta(); });
document.addEventListener("click", (e) => { if (!$("contaMenu").hidden && !e.target.closest(".conta")) fecharConta(); });
document.addEventListener("keydown", (e) => { if (e.key !== "Escape") return; if (!$("contaMenu").hidden){ fecharConta(); $("avatarBtn").focus(); } if ($("side").classList.contains("aberto")){ fecharMenu(); $("menuBtn").focus(); } });
$("suporteBtn").onclick = () => irPara("suporte");
// ---------- plano Agência: quem entrou pelo site da agência vê os outros canais e volta para lá ----------
function renderAgencia(ag){
  const box = $("agBloco"); box.textContent = ""; box.hidden = !ag;
  if (!ag) return;
  const cores = ["#0d7a5c","#2563c9","#c25a12","#c2387a","#7a4fc4","#3f4a55","#b86e00","#1f8a9e"];
  const corDe = (s) => { let h = 0; for (const c of s) h = (h * 31 + c.charCodeAt(0)) >>> 0; return cores[h % cores.length]; };
  const ini = (n) => { const p = (n || "?").split(/\s+/).filter(w => w.length > 2); return ((p[0] || n || "?")[0] + (p[1] ? p[1][0] : "")).toUpperCase(); };
  if (ag.u){ const v = el("a","ag-volta","← " + (ag.n || "Agência")); v.href = ag.u; v.title = "Voltar para todos os canais"; box.appendChild(v); }
  if (ag.c && ag.c.length > 1 && ag.u){
    box.appendChild(el("div","ag-rot","Canais"));
    const l = el("div","ag-lista");
    for (const [ap, nome] of ag.c){
      const a = el("a","ag-canal"); a.href = ag.u + "entrar/" + encodeURIComponent(ap);
      if (ap === ag.a) a.setAttribute("aria-current","page");
      const av = el("span","ag-av", ini(nome)); av.style.background = corDe(ap);
      a.append(av, document.createTextNode(nome)); l.appendChild(a);
    }
    box.appendChild(l);
  }
  if (ag.so_leitura) box.appendChild(el("span","chip neutral","Só leitura"));
  else if (ag.nivel === "conversas") box.appendChild(el("span","chip neutral","Números e conversas"));
  // marca da agência: cor (se a pessoa não escolheu outra em Aparência) e logo
  if (ag.cor && !store.get("bc.cor","")){ if (ag.cor === "verde") delete document.documentElement.dataset.cor; else document.documentElement.dataset.cor = ag.cor; }
  if (ag.logo && ag.u){ document.querySelectorAll(".marca-ico").forEach(b => { b.textContent = ""; b.classList.add("com-logo"); const i = new Image(); i.alt = ""; i.src = ag.u + "logo"; i.onerror = () => { b.textContent = "C"; }; b.appendChild(i); }); }
}
// ---------- o canal aprova a agência e escolhe o nível de acesso ----------
const AG_NIVEIS = [["leitura","Só ver os números","A agência vê os números e relatórios. Não responde, não edita e não envia nada."],
                   ["conversas","Números e conversas","Também responde e modera comentários e usa os recados. Não edita nem envia vídeos."],
                   ["completo","Acesso completo","Pode fazer tudo que você faz no painel: editar, agendar e enviar vídeos, conectar contas."]];
function agNiveis(nome, atual){
  const box = el("div","ag-niveis");
  for (const [v, t, d] of AG_NIVEIS){
    const l = document.createElement("label"); const i = document.createElement("input"); i.type = "radio"; i.name = nome; i.value = v; i.checked = v === atual;
    const tx = el("div"); tx.append(el("b","",t), el("span","",d)); l.append(i, tx); box.appendChild(l);
  }
  return {box, valor: () => (box.querySelector("input:checked") || {}).value};
}
async function agDecidir(acao, nivel){
  try{ const j = await api("/api/vinculo", {method:"POST", json:{acao, nivel}}); euInfo.vinculo = j.vinculo;
    toast({aprovar:"Agência aprovada.", nivel:"Acesso da agência atualizado.", recusar:"Pedido recusado.", remover:"A agência não tem mais acesso a este canal."}[acao]);
    renderVinculo(); if (!$("agAcessoBox").hidden) abrirAcessoAgencia(); }
  catch(e){ toast(errCopy(e)); }
}
function renderVinculo(){
  const v = euInfo && euInfo.vinculo, box = $("agPedidoBox");
  $("agAcessoBtn").hidden = !v;
  box.textContent = ""; box.hidden = !(v && v.status === "pendente");
  if (box.hidden) return;
  box.append(el("strong","", (v.agencia || "Uma agência") + " pediu para gerenciar este canal."));
  box.append(el("p","explain","Se você aprovar, o canal aparece no painel da agência e a equipe dela entra aqui sem sua senha. Escolha o que ela pode fazer. Dá para mudar ou tirar o acesso quando quiser, em Acesso da agência (no menu do seu nome)."));
  const n = agNiveis("agNivelPedido", "leitura"); box.append(n.box);
  const r = el("div","row"); r.style.justifyContent = "flex-start"; r.style.gap = "8px";
  const ok = el("button","btn primary","Aprovar"); ok.type = "button"; ok.onclick = () => agDecidir("aprovar", n.valor());
  const no = el("button","btn","Recusar"); no.type = "button";
  no.onclick = () => { if (no.dataset.arm !== "1"){ no.dataset.arm = "1"; no.textContent = "Recusar mesmo?"; return; } agDecidir("recusar"); };
  r.append(ok, no); box.append(r);
}
function abrirAcessoAgencia(){
  const v = euInfo && euInfo.vinculo, c = $("agAcessoCorpo"); c.textContent = "";
  if (!v){ c.append(el("p","explain","Nenhuma agência pediu este canal.")); }
  else if (v.status === "pendente"){ c.append(el("p","explain", (v.agencia || "Uma agência") + " pediu acesso. Responda no aviso no topo da Visão geral.")); }
  else if (v.status === "aprovado"){
    c.append(el("p","explain", (v.agencia || "A agência") + (v.agencia_dominio ? " (" + v.agencia_dominio + ")" : "") + " tem acesso a este canal" + (v.decidido_por ? ", liberado por " + v.decidido_por : "") + "."));
    const n = agNiveis("agNivelMudar", v.nivel); c.append(n.box);
    const r = el("div","row"); r.style.justifyContent = "flex-start"; r.style.gap = "8px";
    const sv = el("button","btn primary","Salvar nível"); sv.type = "button"; sv.onclick = () => agDecidir("nivel", n.valor());
    const rm = el("button","btn","Tirar o acesso da agência"); rm.type = "button"; rm.style.color = "var(--bad)";
    rm.onclick = () => { if (rm.dataset.arm !== "1"){ rm.dataset.arm = "1"; rm.textContent = "Tirar mesmo?"; return; } agDecidir("remover"); };
    r.append(sv, rm); c.append(r);
  } else {
    c.append(el("p","explain", (v.agencia || "A agência") + (v.status === "recusado" ? " teve o pedido recusado." : " está sem acesso (você tirou).") + " Se mudar de ideia, dá para liberar de novo:"));
    const n = agNiveis("agNivelVoltar", "leitura"); c.append(n.box);
    const b = el("button","btn primary","Liberar de novo"); b.type = "button"; b.style.alignSelf = "flex-start"; b.onclick = () => agDecidir("aprovar", n.valor()); c.append(b);
  }
  $("agAcessoBox").hidden = false; setTimeout(() => $("agAcessoFechar").focus(), 30);
}
$("agAcessoBtn").onclick = abrirAcessoAgencia;
$("agAcessoFechar").onclick = () => { $("agAcessoBox").hidden = true; };
$("agAcessoBox").addEventListener("click", (e) => { if (e.target.id === "agAcessoBox") $("agAcessoBox").hidden = true; });
function start(me){
  euInfo = me; marcarWho(); renderGoogle(); renderTeste(); marcaPlataforma(); loadSuporte(); renderAgencia(me.agencia); renderVinculo();
  aplicarMarca(me.painel, me.google && me.google.canal); podeComentar = !!me.comentarios;
  if (me.teste && me.teste.acabou) return;  // teste terminou: não busca dados
  if (started){ loadAll(false); return; }
  started = true;
  loadAll(false); loadEvals(); loadRecados(); loadAgenda(); loadProgramados(false); loadComentarios(false); loadGerenciar(); loadAtividade();
  setInterval(() => { if (!document.hidden) loadRecados(); }, 15000);
  setInterval(() => { if (!document.hidden && S.tab === "comentarios") loadComentarios(false); }, 60000);
}
// ---------- Instagram (API oficial da Meta) ----------
const IG_TABS = ["ig_geral","ig_posts","ig_publico","ig_coment"];
const IG = {resumo:null, metricas:null, posts:null, publico:null, coment:null, err:{}, carregando:{}, chave:{}, at:null};
let igQuem = store.get("ig.quem","seguidores"), igPer = store.get("ig.per","this_month"), igFiltro = "todos", igDelArm = null, igRespAberta = null;
const IG_TIPO = {reel:"Reel", carrossel:"Carrossel", foto:"Foto", "vídeo":"Vídeo", story:"Story", post:"Post"};
const IG_GENERO = {F:"Mulheres", M:"Homens", U:"Não informado"};
function igInfo(){ return (euInfo && euInfo.instagram) || {conectado:false}; }
function igCarregar(qual, ferramenta, args, fresco){
  const chave = ferramenta + JSON.stringify(args || {});
  if (!fresco && IG.chave[qual] === chave && (IG[qual] || IG.carregando[qual])) return;
  IG.chave[qual] = chave; IG.carregando[qual] = true; IG.err[qual] = null;
  const qs = new URLSearchParams(Object.entries(args || {}).map(([a,b]) => [a, String(b)])); if (fresco) qs.set("fresco","1");
  api("/api/dados/" + ferramenta + "?" + qs).then(j => { if (IG.chave[qual] !== chave) return; IG[qual] = j.dados; IG.at = Math.min(IG.at || Infinity, j.em || Date.now()); IG.carregando[qual] = false; scheduleRender(); },
    e => { if (IG.chave[qual] !== chave) return; IG.err[qual] = e; IG.carregando[qual] = false; scheduleRender(); });
}
function igLoad(fresco){
  if (!igInfo().conectado) return;
  const p = periodo();
  if (S.tab === "ig_geral"){ igCarregar("resumo","ig_resumo",{},fresco); igCarregar("metricas","ig_metricas",Object.assign({inicio:p.inicio, fim:p.fim}, fmtAtual() ? {tipo:fmtAtual()} : {}),fresco); igCarregar("posts","ig_posts",{limite:30},fresco); }
  if (S.tab === "ig_posts") igCarregar("posts","ig_posts",{limite:30},fresco);
  if (S.tab === "ig_publico") igCarregar("publico","ig_publico",{quem:igQuem, periodo:igPer},fresco);
  if (S.tab === "ig_coment") igCarregar("coment","ig_comentarios",{limite:150},fresco);
}
function igEstado(box, qual){
  if (IG.err[qual] && !IG[qual]){ box.innerHTML = '<div class="card"><p class="msg-erro"></p></div>'; box.querySelector("p").textContent = errCopy(IG.err[qual]); return true; }
  if (!IG[qual]){ box.innerHTML = '<div class="card"><div class="empty">Carregando dados do Instagram…</div></div>'; return true; }
  return false;
}
function igConectarCard(box){
  const i = igInfo();
  const token = `<div class="row ig-token"><input id="igToken" type="password" autocomplete="off" placeholder="Token de acesso (IG… ou EAA…)" aria-label="Token do Instagram"></div>
    <div class="row ig-token"><input id="igContaId" inputmode="numeric" autocomplete="off" placeholder="ID da conta do Instagram (só se o site pedir)" aria-label="ID da conta do Instagram"><button class="btn primary" id="igSalvar" type="button">Salvar token</button></div>
    <p class="explain" id="igMsg"></p>`;
  box.innerHTML = i.pode_conectar
    ? `<div class="card ig-conectar"><h2>Conectar o Instagram</h2>
      <p>Abre uma janelinha da Meta: entre com o seu Instagram, confira a conta e clique em <strong>Continuar</strong>. A janelinha fecha sozinha e os números aparecem aqui.</p>
      <p><a class="btn primary" href="/api/instagram/conectar" id="igConectarBtn">Conectar Instagram</a></p>
      <p class="explain">${i.login === "fb"
        ? "A conta do Instagram precisa ser <strong>profissional</strong> (Empresa ou Criador de conteúdo). Na tela da Meta, o campo de contas de anúncio é opcional e pode ficar vazio."
        : "A conta do Instagram precisa ser <strong>profissional</strong> (Empresa ou Criador de conteúdo)."}
      Dá para tirar o acesso quando quiser, aqui no painel ou nas configurações do Instagram.</p>
      <details class="ig-avancado"><summary>Avançado: colar um token</summary>${token}</details></div>`
    : `<div class="card ig-conectar"><h2>Conectar o Instagram</h2>
      <p>Precisa ser uma conta <strong>profissional</strong> (Empresa ou Criador de conteúdo). Os dados vêm da API oficial da Meta.</p>
      <p class="explain">Cole o token gerado no painel de desenvolvedor da Meta (app → Instagram → 2. Gerar tokens de acesso). Serve token que começa com IG ou com EAA.</p>${token}</div>`;
  const cb = $("igConectarBtn");
  if (cb) cb.onclick = (e) => {  // abre numa janelinha; o painel fica atrás e atualiza sozinho quando ela fecha
    const w = window.open("about:blank", "ig_login", "popup,width=520,height=720");
    if (!w) return;  // bloqueador de pop-up: segue na mesma aba
    e.preventDefault();
    try{ w.sessionStorage.setItem("bc.igpopup", "1"); }catch(_){}
    w.location.href = cb.href; w.focus();
    const t = setInterval(() => { if (w.closed){ clearInterval(t); igVoltou({instagram:"fechou"}); } }, 700);
  };
  $("igSalvar").onclick = async () => {
    const t = $("igToken").value.trim(); if (!t){ $("igMsg").textContent = "Cole o token primeiro."; return; }
    $("igSalvar").disabled = true; $("igMsg").textContent = "Conferindo com a Meta…";
    try{ const j = await api("/api/instagram/token", {method:"POST", json:{token:t, conta_id:$("igContaId").value.trim()}}); euInfo.instagram = j.instagram; toast("Instagram conectado: @" + (j.instagram.usuario || "")); marcaPlataforma(); igLoad(true); render(); }
    catch(e){ $("igMsg").textContent = errCopy(e); }
    finally{ const b = $("igSalvar"); if (b) b.disabled = false; }
  };
}
function igLinhaConta(){
  const i = igInfo();
  const d = el("div","row ig-conta");
  const t = el("span","explain", "Conectado" + (i.usuario ? " como @" + i.usuario : "") + (i.autor ? " por " + i.autor : "") + (i.api === "fb" ? (i.vence ? " · o token vence em " + i.vence : " · token sem vencimento") : (i.vence ? " · o acesso renova sozinho (vence " + i.vence + " se ninguém abrir o painel)" : "")));
  const b = el("button","btn sm","Desconectar"); b.type = "button";
  b.onclick = async () => {
    if (b.dataset.arm !== "1"){ b.dataset.arm = "1"; b.textContent = "Desconectar mesmo?"; setTimeout(() => { b.dataset.arm = ""; b.textContent = "Desconectar"; }, 4000); return; }
    try{ const j = await api("/api/instagram/desconectar", {method:"POST", json:{}}); euInfo.instagram = j.instagram; Object.assign(IG, {resumo:null, metricas:null, posts:null, publico:null, coment:null, chave:{}}); render(); }
    catch(e){ toast(errCopy(e)); }
  };
  d.append(t, b); return d;
}
function igPostsFiltrados(){
  const f = S.plat === "ig" ? fmtAtual() : "";
  return asArr(IG.posts).filter(p => !f || (f === "reels" ? p.tipo === "reel" : f === "feed" ? ["foto","carrossel","vídeo","post"].includes(p.tipo) : p.tipo === "story"));
}
const igSemStories = () => fmtAtual() === "stories" ? "Stories somem depois de 24 h e não entram na lista de posts; os totais acima já mostram só stories." : null;
function igData(iso){ return iso ? new Date(iso).toLocaleDateString("pt-BR", {day:"2-digit", month:"2-digit", year:"2-digit"}) : "—"; }
const igNum = (v) => v == null ? "—" : fmt.format(n(v));
function igRenderGeral(box){
  if (igEstado(box, "metricas")){ box.prepend(igLinhaConta()); return; }
  const r = IG.resumo && !Array.isArray(IG.resumo) ? IG.resumo : {};
  const m = IG.metricas || {}, t = m.totais || {};
  box.textContent = "";
  box.appendChild(igLinhaConta());
  const k = el("div","grid kpis");
  k.append(kpi("Seguidores", igNum(r.followers_count), "@" + (r.username || "")),
    kpi("Visualizações", igNum(t.views), "no período"),
    kpi("Contas alcançadas", igNum(t.reach), m.alcance_somado_de_janelas ? "soma de janelas de 30 dias" : "pessoas diferentes"),
    kpi("Interações", igNum(t.total_interactions), igNum(t.accounts_engaged) + " contas engajadas"),
    kpi("Curtidas", igNum(t.likes), igNum(t.comments) + " comentários"),
    kpi("Salvamentos", igNum(t.saves), igNum(t.shares) + " compartilhamentos"));
  if (t.seguiram != null) k.append(kpi("Novos seguidores", igNum(t.seguiram), igNum(t.deixaram_de_seguir) + " deixaram de seguir"));
  if (t.profile_links_taps != null) k.append(kpi("Toques em links", igNum(t.profile_links_taps), "da bio e botões do perfil"));
  box.appendChild(k);
  const dias = asArr(m.por_dia);
  const c = el("div","card"); c.innerHTML = '<div class="row"><h2>Alcance por dia</h2><span class="explain">Contas diferentes que viram algo seu no dia' + (fmtAtual() ? " · todos os formatos (a Meta não separa por dia)" : "") + '</span></div><div class="chart"></div>';
  box.appendChild(c);
  barChart(c.querySelector(".chart"), dias.map(d => d.dia), [{name:"alcance", values: dias.map(d => n(d.alcance))}], {h:190, xfmt: shortDate, label:"Alcance"});
  const ps = igPostsFiltrados().filter(p => p.alcance != null).sort((a,b) => n(b.alcance) - n(a.alcance)).slice(0,5);
  const c2 = el("div","card"); c2.innerHTML = '<div class="row"><h2>Posts que mais alcançaram</h2><span class="explain">Entre os 30 mais recentes</span></div>';
  if (!IG.posts) c2.appendChild(el("div","empty","Carregando posts…"));
  else if (!ps.length) c2.appendChild(el("div","empty", igSemStories() || "Nenhum post com métricas ainda."));
  else { const l = el("div","ig-top"); ps.forEach(p => l.appendChild(igPostLinha(p))); c2.appendChild(l); }
  box.appendChild(c2);
}
function igMini(url){ const i = document.createElement("img"); i.alt = ""; i.loading = "lazy"; i.referrerPolicy = "no-referrer"; if (typeof url === "string" && url.startsWith("https://")) i.src = url; return i; }
function igPostLinha(p){
  const a = el("a","ig-post"); if (typeof p.link === "string" && p.link.startsWith("https://")){ a.href = p.link; a.target = "_blank"; a.rel = "noopener"; }
  a.appendChild(igMini(p.miniatura));
  const t = el("div","ig-post-txt");
  t.append(el("span","cm-vid", (IG_TIPO[p.tipo] || p.tipo) + " · " + igData(p.publicado)), el("span","ig-leg", (p.legenda || "(sem legenda)").split("\n")[0]));
  t.appendChild(el("span","ig-nums", igNum(p.alcance) + " alcance · " + igNum(p.visualizacoes) + " visualizações · " + igNum(p.curtidas) + " curtidas · " + igNum(p.salvamentos) + " salvos · " + igNum(p.compartilhamentos) + " compart."));
  a.appendChild(t); return a;
}
let igSort = "publicado", igDir = -1;
function igRenderPosts(box){
  if (igEstado(box, "posts")) return;
  box.textContent = "";
  const cols = [["publicado","Data"],["tipo","Tipo"],["legenda","Post"],["alcance","Alcance"],["visualizacoes","Visualiz."],["curtidas","Curtidas"],["comentarios","Coment."],["salvamentos","Salvos"],["compartilhamentos","Compart."],["seguiram","Seguiram"],["tempo_medio_s","Tempo"]];
  if (!igPostsFiltrados().length){ box.innerHTML = '<div class="card"><div class="empty"></div></div>'; box.querySelector(".empty").textContent = igSemStories() || "Nenhum post desse formato entre os 30 mais recentes."; return; }
  const lista = igPostsFiltrados().slice().sort((a,b) => { const x = a[igSort], y = b[igSort]; return (typeof x === "string" || typeof y === "string" ? String(x||"").localeCompare(String(y||"")) : n(x) - n(y)) * igDir; });
  const w = el("div","tablewrap"); const tb = el("table","ig-tab"); const th = el("thead"); const tr = el("tr");
  for (const [k, rot] of cols){ const h = el("th", k === "legenda" ? "ig-th-post" : k === "tipo" || k === "publicado" ? "ig-esq" : "num", rot + (igSort === k ? (igDir < 0 ? " ↓" : " ↑") : "")); h.style.cursor = "pointer"; h.onclick = () => { if (igSort === k) igDir = -igDir; else { igSort = k; igDir = -1; } render(); }; tr.appendChild(h); }
  th.appendChild(tr); tb.appendChild(th); const body = el("tbody");
  for (const p of lista){
    const r = el("tr");
    r.appendChild(el("td","ig-esq", igData(p.publicado))); r.appendChild(el("td","ig-esq", IG_TIPO[p.tipo] || p.tipo));
    const td = el("td","ig-td-post"); const cel = el("div","ig-cel"); td.appendChild(cel); cel.appendChild(igMini(p.miniatura));
    const a = el("a","", (p.legenda || "(sem legenda)").split("\n")[0].slice(0,80)); if (typeof p.link === "string" && p.link.startsWith("https://")){ a.href = p.link; a.target = "_blank"; a.rel = "noopener"; }
    a.title = p.legenda || ""; cel.appendChild(a); r.appendChild(td);
    for (const k of ["alcance","visualizacoes","curtidas","comentarios","salvamentos","compartilhamentos","seguiram"]) r.appendChild(el("td","num", igNum(p[k])));
    r.appendChild(el("td","num", p.tempo_medio_s == null ? "—" : fmt1.format(p.tempo_medio_s) + "s"));
    body.appendChild(r);
  }
  tb.appendChild(body); w.appendChild(tb);
  const c = el("div","card"); c.innerHTML = '<div class="row"><h2>Posts recentes</h2><span class="explain">Clique no título da coluna para ordenar</span></div>'; c.appendChild(w);
  c.appendChild(el("p","explain","Alcance = contas diferentes que viram. Visualizações contam repetições. Salvamentos e compartilhamentos são os sinais que mais ajudam um post a ser mostrado para mais gente."));
  box.appendChild(c);
}
function igRenderPublico(box){
  box.textContent = "";
  const ctl = el("div","row");
  const s1 = document.createElement("select"); s1.setAttribute("aria-label","Quem");
  [["seguidores","Seguidores"],["engajados","Quem interagiu"],["alcancados","Quem foi alcançado"]].forEach(([v,t]) => { const o = el("option","",t); o.value = v; s1.appendChild(o); }); s1.value = igQuem;
  const s2 = document.createElement("select"); s2.setAttribute("aria-label","Período");
  [["this_month","Último mês"],["this_week","Última semana"]].forEach(([v,t]) => { const o = el("option","",t); o.value = v; s2.appendChild(o); }); s2.value = igPer;
  s1.onchange = () => { igQuem = s1.value; store.set("ig.quem", igQuem); igLoad(false); render(); };
  s2.onchange = () => { igPer = s2.value; store.set("ig.per", igPer); igLoad(false); render(); };
  const sel = el("div","row"); sel.append(s1, s2); ctl.append(el("h2","","Público do Instagram"), sel); box.appendChild(ctl);
  const corpo = el("div","grid"); box.appendChild(corpo);
  if (igEstado(corpo, "publico")) return;
  const P = IG.publico || {};
  const lista = (k) => asArr(P[k]).map(r => ({...r, v:n(r.contas)})).filter(r => r.v > 0);
  const pctF = (arr) => { const t = arr.reduce((a,x) => a+x.v, 0) || 1; return it => fmt.format(it.v) + " · " + fmt1.format(it.v/t*100) + "%"; };
  const card = (titulo, itens, f, vazio) => { const c = el("div","card"); c.appendChild(el("h2","",titulo)); const d = el("div"); c.appendChild(d); itens.length ? hbars(d, itens, f) : d.appendChild(el("div","empty", vazio)); return c; };
  const sem = P.aviso || "Sem dados para este recorte.";
  const g2 = el("div","grid two");
  const gen = lista("gender").map(r => ({label: IG_GENERO[r.valor] || r.valor, v:r.v}));
  const age = lista("age").sort((a,b) => String(a.valor).localeCompare(String(b.valor))).map(r => ({label: r.valor, v:r.v}));
  g2.append(card("Gênero", gen, pctF(gen), sem), card("Idade", age, pctF(age), sem));
  corpo.appendChild(g2);
  const cids = lista("city");
  const mc = el("div","card"); mc.innerHTML = '<h2>Mapa</h2><div class="mapa-wrap"><div class="mapa"></div><div><h3>Estados</h3><div class="ig-est"></div><h3>Cidades</h3><div class="ig-cid"></div></div></div><p class="explain">A Meta manda a cidade com o estado; o mapa liga cada uma à tabela de municípios do IBGE. Só entram as cidades com mais contas (a Meta corta as menores).</p>';
  corpo.appendChild(mc);
  const porUF = {}; cids.forEach(c => { if (!c.uf) return; const e = porUF[c.uf] = porUF[c.uf] || {uf:c.uf, v:0, cidades:0}; e.v += c.v; e.cidades++; });
  const ests = Object.values(porUF).sort((a,b) => b.v - a.v);
  desenharMapaBR(mc.querySelector(".mapa"), cids.map(c => ({nome:c.cidade || c.valor, uf:c.uf, lat:c.lat, lon:c.lon, v:c.v})), ests, "contas");
  const nomeUF = (uf) => { const u = (typeof BR_MAPA !== "undefined" ? BR_MAPA.ufs : []).find(x => x.uf === uf); return u ? u.nome : uf; };
  const ei = ests.map(e => ({label:nomeUF(e.uf), v:e.v})), ci = cids.slice(0,15).map(c => ({label:(c.cidade || c.valor) + (c.uf ? " · " + c.uf : ""), v:c.v}));
  ei.length ? hbars(mc.querySelector(".ig-est"), ei, pctF(ei)) : mc.querySelector(".ig-est").appendChild(el("div","empty", sem));
  if (ci.length) hbars(mc.querySelector(".ig-cid"), ci, pctF(ci));
  const regiao = new Intl.DisplayNames(["pt-BR"], {type:"region"});
  const pais = lista("country").map(r => { let nome = r.valor; try { nome = regiao.of(r.valor) || r.valor; } catch(e){} return {label:nome, v:r.v}; });
  corpo.appendChild(card("Países", pais.slice(0,10), pctF(pais), sem));
}
function igFiltrados(){
  const l = asArr(IG.coment);
  if (igFiltro === "sem") return l.filter(c => !c.respondido && !c.meu);
  if (igFiltro === "ocultos") return l.filter(c => c.oculto);
  return l;
}
async function igAcao(c, tipo, extra){
  try{
    if (tipo === "apagar") await api("/api/instagram/comentarios/" + c.id, {method:"DELETE"});
    else await api("/api/instagram/comentarios/" + c.id + "/" + tipo, {method:"POST", json:extra || {}});
    toast({responder:"Resposta publicada.", ocultar: extra && extra.oculto === false ? "Comentário visível de novo." : "Comentário oculto.", apagar:"Comentário apagado."}[tipo]);
    igRespAberta = null; igLoad(true);
  }catch(e){ toast(errCopy(e)); }
}
function igRenderComent(box){
  box.textContent = "";
  const topo = el("div","row"); topo.appendChild(el("h2","","Comentários do Instagram"));
  const seg = el("div","seg"); seg.setAttribute("role","group");
  [["todos","Todos"],["sem","Sem resposta"],["ocultos","Ocultos"]].forEach(([v,t]) => { const b = el("button","",t); b.type = "button"; b.setAttribute("aria-pressed", String(igFiltro === v)); b.onclick = () => { igFiltro = v; render(); }; seg.appendChild(b); });
  const at = el("button","btn sm","Atualizar"); at.type = "button"; at.onclick = () => igLoad(true);
  const dir = el("div","row"); dir.append(seg, at); topo.appendChild(dir); box.appendChild(topo);
  const corpo = el("div","grid"); box.appendChild(corpo);
  if (igEstado(corpo, "coment")) return;
  const lista = igFiltrados();
  if (!lista.length){ corpo.appendChild(el("div","card empty", igFiltro === "todos" ? "Nenhum comentário nos posts recentes." : "Nada aqui.")); return; }
  const wrap = el("div","ig-coments"); corpo.appendChild(wrap);
  for (const c of lista.slice(0,100)){
    const card = el("div","card ig-c" + (c.oculto ? " ig-oculto" : ""));
    const head = el("div","cm-head"); head.append(el("strong","","@" + (c.autor || "?")), el("span","cm-vid", igData(c.quando) + (c.oculto ? " · oculto" : "") + (c.respondido ? " · respondido" : "")));
    card.appendChild(head); card.appendChild(el("div","cm-text", c.texto));
    if (c.post_legenda || c.post_link){ const a = el("a","cm-vid", "No post: " + (c.post_legenda || "ver post").split("\n")[0]); if (typeof c.post_link === "string" && c.post_link.startsWith("https://")){ a.href = c.post_link; a.target = "_blank"; a.rel = "noopener"; } card.appendChild(a); }
    for (const r of asArr(c.respostas)){ const d = el("div","cm-c reply"); d.append(el("strong","","@" + (r.autor || "?")), el("span","cm-text", r.texto)); card.appendChild(d); }
    const acts = el("div","row ig-acts");
    if (!c.meu){
      const br = el("button","btn sm","Responder"); br.type = "button"; br.onclick = () => { igRespAberta = igRespAberta === c.id ? null : c.id; render(); };
      acts.appendChild(br);
    }
    const bo = el("button","btn sm", c.oculto ? "Mostrar" : "Ocultar"); bo.type = "button"; bo.onclick = () => igAcao(c, "ocultar", {oculto: !c.oculto});
    const bd = el("button","btn sm", igDelArm === c.id ? "Apagar de vez?" : "Apagar"); bd.type = "button";
    if (igDelArm === c.id) bd.classList.add("danger");
    bd.onclick = () => { if (igDelArm !== c.id){ igDelArm = c.id; render(); setTimeout(() => { if (igDelArm === c.id){ igDelArm = null; render(); } }, 4000); return; } igDelArm = null; igAcao(c, "apagar"); };
    acts.append(bo, bd); card.appendChild(acts);
    if (igRespAberta === c.id){
      const f = el("div","ig-resp"); const ta = document.createElement("textarea"); ta.rows = 3; ta.maxLength = 2200; ta.placeholder = "Sua resposta (aparece para todos)"; ta.id = "igResp";
      const env = el("button","btn primary sm","Publicar resposta"); env.type = "button";
      env.onclick = () => { const t = ta.value.trim(); if (!t) return; env.disabled = true; igAcao(c, "responder", {texto: "@" + c.autor + " " + t}); };
      f.append(ta, env); card.appendChild(f); setTimeout(() => { const x = $("igResp"); if (x && document.activeElement !== x) x.focus(); }, 30);
    }
    wrap.appendChild(card);
  }
}
function renderInstagram(){
  const box = $("ig_" + S.tab.slice(3) + "_box"); if (!box) return;
  if (!igInfo().conectado){ igConectarCard(box); return; }
  if (document.activeElement && document.activeElement.id === "igResp") return;  // não apaga o que a pessoa está digitando
  igLoad(false);
  if (S.tab === "ig_geral") igRenderGeral(box);
  if (S.tab === "ig_posts") igRenderPosts(box);
  if (S.tab === "ig_publico") igRenderPublico(box);
  if (S.tab === "ig_coment") igRenderComent(box);
}
(() => {
  const r = new URLSearchParams(location.search).get("instagram");
  if (!r) return;
  const motivo = new URLSearchParams(location.search).get("motivo");
  const msg = {ok:"Instagram conectado!", cancelado:"Conexão com o Instagram cancelada.", erro:"Não deu para conectar o Instagram." + (motivo ? " " + motivo : " Tente de novo.")}[r];
  let popup = false; try{ popup = sessionStorage.getItem("bc.igpopup") === "1"; sessionStorage.removeItem("bc.igpopup"); }catch(_){}
  if (popup){  // voltou dentro da janelinha: avisa o painel e fecha
    try{ new BroadcastChannel("bc-ig").postMessage({instagram:r, motivo}); }catch(_){}
    window.close();
    document.documentElement.innerHTML = '<body style="font:16px system-ui,sans-serif;padding:24px">' + (r === "ok" ? "Instagram conectado! Pode fechar esta janela." : "Pode fechar esta janela e voltar ao painel.") + "</body>";
    throw new Error("janela do login do Instagram");  // para o resto do painel não rodar aqui
  }
  history.replaceState(null, "", location.pathname);
  if (r === "ok"){ S.plat = "ig"; store.set("bc.plat", "ig"); S.tab = "ig_geral"; store.set("bc.tab", "ig_geral"); }
  if (msg) setTimeout(() => toast(msg, r === "erro" ? 9000 : 2600), 300);
})();
// ---------- mídia kit: página com os números do canal e do Instagram para mandar a marcas ----------
const KIT = {dados:null, gen:0};
const ICON_YT = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="5" width="20" height="14" rx="4"/><path d="M10 9l5 3-5 3z" style="fill:var(--panel);stroke:none"/></svg>';
const ICON_IG = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="5" fill="none" stroke-width="2.2" style="fill:none"/><circle cx="12" cy="12" r="4" stroke-width="2.2" style="fill:none"/><circle cx="17.3" cy="6.7" r="1.3" style="stroke:none"/></svg>';
const kitYtOk = () => !(euInfo && euInfo.google) || !!euInfo.google.conectado;
const compacto = (v) => { v = n(v); if (v >= 1e6) return fmt1.format(v/1e6).replace(/,0$/,"") + " mi"; if (v >= 1e4) return fmt1.format(v/1e3).replace(/,0$/,"") + " mil"; return fmt.format(Math.round(v)); };
function kitBuscar(){
  const dias = Number($("kitDias").value) || 30, p = range(dias), gen = ++KIT.gen;
  const pega = (f, a) => api("/api/dados/" + f + "?" + new URLSearchParams(a || {})).then(j => j.dados);
  const yt = kitYtOk() ? Promise.allSettled([pega("canal_resumo"), pega("metricas_diarias", p), pega("metricas_por_video", {...p, limite:6}), pega("perfil_do_publico", p), pega("listar_videos", {limite:30})]) : Promise.resolve(null);
  const ig = igInfo().conectado ? Promise.allSettled([pega("ig_resumo"), pega("ig_metricas", p), pega("ig_publico", {quem:"seguidores", periodo:"this_month"}), pega("ig_posts", {limite:30})]) : Promise.resolve(null);
  KIT.dados = null; kitRender();
  Promise.all([yt, ig]).then(([y, i]) => {
    if (gen !== KIT.gen) return;
    const v = (r) => r && r.status === "fulfilled" ? r.value : null;
    KIT.dados = {dias, yt: y && {canal:v(y[0]), diarias:asArr(v(y[1])), videos:asArr(v(y[2])), publico:v(y[3]) || {}, lista:asArr(v(y[4])), erro: y[0].status === "rejected" ? y[0].reason : null},
                 ig: i && {perfil:v(i[0]) || {}, met:v(i[1]) || {}, publico:v(i[2]) || {}, posts:asArr(v(i[3])), erro: i[0].status === "rejected" ? i[0].reason : null}};
    kitRender();
  });
}
function kitEditavel(cls, chave, ph){
  const d = el("div", "kit-edit " + cls); d.contentEditable = "true"; d.dataset.ph = ph; d.textContent = store.get(chave, "");
  d.addEventListener("input", () => store.set(chave, d.innerText.trim()));
  d.addEventListener("paste", (e) => { e.preventDefault(); document.execCommand("insertText", false, (e.clipboardData || window.clipboardData).getData("text")); });
  return d;
}
function kitBarras(titulo, itens, frase){
  const c = el("div"); c.appendChild(el("h3","",titulo));
  if (frase) c.appendChild(el("p","kit-frase",frase));
  const d = el("div"); c.appendChild(d);
  itens.length ? hbars(d, itens, it => fmt1.format(it.v) + "%") : d.appendChild(el("div","empty","Sem dados suficientes ainda."));
  return c;
}
const pctDe = (arr) => { const t = arr.reduce((a,x) => a + x.v, 0) || 1; return arr.map(x => ({...x, v: x.v / t * 100})); };
function kitMaior(genero){ const g = genero.slice().sort((a,b) => b.v - a.v)[0]; return g ? fmt1.format(g.v) + "% " + g.label.toLowerCase() : ""; }
function kitIdadeFrase(idade){
  // a faixa dupla vizinha com mais gente: "62% têm de 18 a 34 anos"
  let b = null; for (let i = 0; i + 1 < idade.length; i++){ const v = idade[i].v + idade[i+1].v; if (!b || v > b.v) b = {v, a:idade[i].label, z:idade[i+1].label}; }
  if (!b) return idade[0] ? fmt1.format(idade[0].v) + "% têm " + idade[0].label + " anos" : "";
  const de = (String(b.a).match(/\d+/) || [""])[0], ate = /mais/.test(b.z) ? "mais" : (String(b.z).match(/(\d+)\D*$/) || ["",""])[1];
  return fmt1.format(b.v) + "% têm " + (ate === "mais" ? de + " anos ou mais" : "de " + de + " a " + ate + " anos");
}
function kitMapa(cids, ests, unidade, nomeUF){
  const c = el("div"); c.appendChild(el("h3","","Onde estão no Brasil"));
  const m = el("div","kit-mapa"); c.appendChild(m);
  desenharMapaBR(m, cids, ests, unidade);
  const top = pctDe(ests.map(e => ({label:nomeUF(e.uf), v:e.v}))).slice(0,5);
  const d = el("div"); c.appendChild(d); if (top.length) hbars(d, top, it => fmt1.format(it.v) + "%");
  return c;
}
const nomeUF = (uf) => { const u = (typeof BR_MAPA !== "undefined" ? BR_MAPA.ufs : []).find(x => x.uf === uf); return u ? u.nome : uf; };
function kitYoutube(Y, dias){
  const s = el("section","kit-rede"); s.innerHTML = "<h2>" + ICON_YT + "YouTube</h2>";
  if (!Y.canal){ s.appendChild(el("p","msg-erro", Y.erro ? errCopy(Y.erro) : "Não deu para ler o canal agora.")); return s; }
  const tot = Y.diarias.reduce((a,d) => ({v:a.v + n(d.views), m:a.m + n(d.estimatedMinutesWatched), g:a.g + n(d.subscribersGained) - n(d.subscribersLost)}), {v:0, m:0, g:0});
  const pub = Y.lista.filter(v => v.visibilidade !== "private" && v.visibilidade !== "unlisted" && !v.agendado_para).slice(0,10);
  const media = pub.length ? pub.reduce((a,v) => a + n(v.views), 0) / pub.length : null;
  const num = el("div","kit-num");
  const tile = (valor, rot) => { const d = el("div"); d.append(el("b","",valor), el("span","",rot)); num.appendChild(d); };
  tile(compacto(Y.canal.inscritos), "inscritos");
  tile(compacto(tot.v), (Math.round(tot.v) === 1 ? "view" : "views") + " nos últimos " + dias + " dias");
  tile(compacto(tot.m / 60), (Math.round(tot.m / 60) === 1 ? "hora assistida" : "horas assistidas") + " em " + dias + " dias");
  if (media != null) tile(compacto(media), "views por vídeo (média dos " + pub.length + " últimos)");
  if (tot.g > 0) tile("+" + compacto(tot.g), (tot.g === 1 ? "inscrito novo" : "inscritos novos") + " em " + dias + " dias");
  s.appendChild(num);
  const P = Y.publico;
  const gen = pctDe(asArr(P.genero).map(r => ({label: GENDER_NAMES[r.gender] || r.gender, v: n(r.viewerPercentage)})).filter(x => x.v > 0));
  const idade = pctDe(asArr(P.idade).map(r => ({label: AGE_NAMES[r.ageGroup] || r.ageGroup, v: n(r.viewerPercentage)})).filter(x => x.v > 0));
  const regiao = new Intl.DisplayNames(["pt-BR"], {type:"region"});
  const paises = pctDe(asArr(P.paises).map(r => { let nm = r.country; try { nm = regiao.of(r.country) || nm; } catch(e){} return {label:nm, v:n(r.views)}; }).filter(x => x.v > 0)).slice(0,4);
  const aparelhos = pctDe(asArr(P.dispositivos).map(r => ({label: DEVICE_NAMES[r.deviceType] || r.deviceType, v:n(r.views)})).filter(x => x.v > 0)).slice(0,4);
  const g2 = el("div","kit-2");
  const esq = el("div"); esq.append(kitBarras("Gênero", gen, kitMaior(gen)), kitBarras("Idade", idade, kitIdadeFrase(idade)));
  const cids = asArr(P.cidades).filter(c => n(c.views) > 0), ests = asArr(P.estados_pelas_cidades);
  const pa = kitBarras("Países", paises, paises[0] ? fmt1.format(paises[0].v) + "% das views vêm de " + (paises[0].label === "Brasil" ? "brasileiros" : paises[0].label) : ""), ap = kitBarras("Onde assistem", aparelhos, "");
  if (ests.length){
    g2.append(esq, kitMapa(cids.map(c => ({nome:c.city, uf:c.uf, lat:c.lat, lon:c.lon, v:n(c.views)})), ests.map(e => ({uf:e.uf, v:n(e.views), cidades:e.cidades})), "views", nomeUF));
    const g3 = el("div","kit-2"); g3.append(pa, ap); s.append(g2, g3);
  } else { const dir = el("div"); dir.append(pa, ap); g2.append(esq, dir); s.appendChild(g2); }
  const top = Y.videos.filter(v => safeId(v.video)).slice(0,3);
  if (top.length){
    const d = el("div","kit-dest"); d.appendChild(el("h3","","Vídeos em destaque nos últimos " + dias + " dias")); const ol = el("ol");
    for (const v of top){
      const li = el("li"), im = document.createElement("img"); im.alt = ""; im.referrerPolicy = "no-referrer"; im.onerror = () => im.removeAttribute("src"); im.src = "https://i.ytimg.com/vi/" + safeId(v.video) + "/mqdefault.jpg";
      const a = el("a","", v.titulo || v.video); a.href = "https://youtu.be/" + safeId(v.video); a.target = "_blank"; a.rel = "noopener";
      li.append(im, a, el("small","", fmt.format(n(v.views)) + " views · " + fmt1.format(n(v.averageViewPercentage)) + "% assistido")); ol.appendChild(li);
    }
    d.appendChild(ol); s.appendChild(d);
  }
  return s;
}
function kitInstagram(I, dias){
  const s = el("section","kit-rede"); s.innerHTML = "<h2>" + ICON_IG + "Instagram</h2>";
  if (I.erro && !I.perfil.username && I.perfil.followers_count == null){ s.appendChild(el("p","msg-erro", errCopy(I.erro))); return s; }
  const t = (I.met && I.met.totais) || {}, seg = n(I.perfil.followers_count);
  const posts = I.posts.filter(p => p.tipo !== "story");
  const inter = (p) => p.interacoes != null ? n(p.interacoes) : n(p.curtidas) + n(p.comentarios) + n(p.salvamentos) + n(p.compartilhamentos);
  const eng = posts.length && seg ? posts.reduce((a,p) => a + inter(p), 0) / posts.length / seg * 100 : null;
  const alcMed = posts.filter(p => p.alcance != null); const alc = alcMed.length ? alcMed.reduce((a,p) => a + n(p.alcance), 0) / alcMed.length : null;
  const num = el("div","kit-num");
  const tile = (valor, rot) => { const d = el("div"); d.append(el("b","",valor), el("span","",rot)); num.appendChild(d); };
  tile(compacto(seg), "seguidores" + (I.perfil.username ? " · @" + I.perfil.username : ""));
  if (t.reach != null) tile(compacto(t.reach), "contas alcançadas em " + dias + " dias");
  if (t.views != null) tile(compacto(t.views), "visualizações em " + dias + " dias");
  if (alc != null) tile(compacto(alc), "alcance médio por post");
  if (eng != null) tile(fmt1.format(eng) + "%", "engajamento por post");
  s.appendChild(num);
  const lista = (k) => asArr(I.publico[k]).map(r => ({...r, v:n(r.contas)})).filter(r => r.v > 0);
  const gen = pctDe(lista("gender").map(r => ({label: IG_GENERO[r.valor] || r.valor, v:r.v})));
  const idade = pctDe(lista("age").sort((a,b) => String(a.valor).localeCompare(String(b.valor))).map(r => ({label:String(r.valor).replace("-", " a ").replace("+", " ou mais"), v:r.v})));
  const g2 = el("div","kit-2");
  const esq = el("div"); esq.append(kitBarras("Gênero dos seguidores", gen, kitMaior(gen)), kitBarras("Idade dos seguidores", idade, kitIdadeFrase(idade)));
  const cids = lista("city"); const porUF = {};
  cids.forEach(c => { if (!c.uf) return; const e = porUF[c.uf] = porUF[c.uf] || {uf:c.uf, v:0, cidades:0}; e.v += c.v; e.cidades++; });
  const ests = Object.values(porUF).sort((a,b) => b.v - a.v);
  const dir = ests.length ? kitMapa(cids.map(c => ({nome:c.cidade || c.valor, uf:c.uf, lat:c.lat, lon:c.lon, v:c.v})), ests, "contas", nomeUF) : el("div");
  g2.append(esq, dir); s.appendChild(g2);
  const top = posts.filter(p => p.alcance != null).sort((a,b) => n(b.alcance) - n(a.alcance)).slice(0,3);
  if (top.length){
    const d = el("div","kit-dest"); d.appendChild(el("h3","","Posts que mais alcançaram")); const ol = el("ol","ig");
    for (const p of top){
      const li = el("li"), im = igMini(p.miniatura); im.onerror = () => im.removeAttribute("src"); li.appendChild(im);
      const a = el("a","", (p.legenda || IG_TIPO[p.tipo] || "Post").split("\n")[0].slice(0,90)); if (typeof p.link === "string" && p.link.startsWith("https://")){ a.href = p.link; a.target = "_blank"; a.rel = "noopener"; }
      li.append(a, el("small","", (IG_TIPO[p.tipo] || p.tipo) + " · " + fmt.format(n(p.alcance)) + " contas alcançadas · " + fmt.format(n(p.curtidas)) + " curtidas")); ol.appendChild(li);
    }
    d.appendChild(ol); s.appendChild(d);
  }
  return s;
}
function kitRender(){
  const f = $("kitFolha"); f.textContent = "";
  const D = KIT.dados;
  if (!D){ f.appendChild(el("div","empty","Juntando os números do " + (kitYtOk() && igInfo().conectado ? "canal e do Instagram" : kitYtOk() ? "canal" : "Instagram") + "…")); return; }
  const querYt = D.yt && $("kitYt").checked, querIg = D.ig && $("kitIg").checked;
  const nome = (D.yt && D.yt.canal && D.yt.canal.canal) || (D.ig && (D.ig.perfil.name || D.ig.perfil.username)) || "Seu canal";
  const topo = el("div","kit-topo");
  const foto = D.ig && D.ig.perfil.profile_picture_url;
  if (typeof foto === "string" && foto.startsWith("https://")){ const im = document.createElement("img"); im.className = "kit-foto"; im.alt = ""; im.referrerPolicy = "no-referrer"; im.src = foto; topo.appendChild(im); }
  else topo.appendChild(el("div","kit-foto", nome.trim().charAt(0).toUpperCase()));
  const tt = el("div"); tt.appendChild(el("span","eyebrow","Mídia kit"));
  tt.appendChild(el("h1","",nome));
  const redes = []; if (querYt) redes.push("YouTube"); if (querIg) redes.push("Instagram" + (D.ig.perfil.username ? " @" + D.ig.perfil.username : ""));
  tt.appendChild(el("div","kit-redes", redes.join(" · ")));
  topo.appendChild(tt); f.appendChild(topo);
  f.appendChild(kitEditavel("kit-sobre", "bc.kit.sobre", "Clique aqui e escreva em 2 ou 3 linhas sobre o que é o canal e para quem ele fala (some do PDF se ficar vazio)."));
  if (querYt) f.appendChild(kitYoutube(D.yt, D.dias));
  if (querIg) f.appendChild(kitInstagram(D.ig, D.dias));
  if (!querYt && !querIg) f.appendChild(el("div","empty","Marque pelo menos uma rede lá em cima."));
  const rod = el("div","kit-rodape");
  rod.appendChild(kitEditavel("kit-contato", "bc.kit.contato", "Clique e coloque seu contato comercial: e-mail, WhatsApp…"));
  rod.appendChild(el("span","explain","Números oficiais do YouTube Analytics e da Meta, atualizados em " + new Date().toLocaleDateString("pt-BR") + "."));
  f.appendChild(rod);
}
function abrirKit(){
  if (!kitYtOk() && !igInfo().conectado){ toast("Conecte o YouTube ou o Instagram primeiro."); return; }
  $("kitIg").parentElement.hidden = !igInfo().conectado; $("kitYt").parentElement.hidden = !kitYtOk();
  $("kitDias").value = store.get("bc.kit.dias", "30");
  $("kitBox").hidden = false; document.body.classList.add("kit-aberto");
  kitBuscar(); setTimeout(() => $("kitFechar").focus(), 30);
}
function fecharKit(){ $("kitBox").hidden = true; document.body.classList.remove("kit-aberto"); $("kitBtn").focus(); }
$("kitBtn").onclick = abrirKit; $("kitMenuBtn").onclick = abrirKit;
$("kitFechar").onclick = fecharKit;
$("kitDias").onchange = () => { store.set("bc.kit.dias", $("kitDias").value); kitBuscar(); };
$("kitYt").onchange = $("kitIg").onchange = kitRender;
let kitTema = null;
$("kitPdf").onclick = () => { if (!KIT.dados) { toast("Espere os números carregarem."); return; } window.print(); };
// O PDF sai sempre no tema claro, com o nome do canal como nome do arquivo
window.addEventListener("beforeprint", () => { if ($("kitBox").hidden) return; const a = document.documentElement; kitTema = [a.dataset.theme || "", document.title]; a.dataset.theme = "light"; const h = $("kitFolha").querySelector("h1"); document.title = "Mídia kit - " + (h ? h.textContent : ""); });
window.addEventListener("afterprint", () => { if (!kitTema) return; const a = document.documentElement; if (kitTema[0]) a.dataset.theme = kitTema[0]; else delete a.dataset.theme; document.title = kitTema[1]; kitTema = null; });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("kitBox").hidden && !(e.target && e.target.isContentEditable)) fecharKit(); });
let igJaAvisou = false;
function igVoltou(d){
  if (!d || !d.instagram) return;
  if (d.instagram === "fechou"){ if (igJaAvisou){ igJaAvisou = false; return; } }  // janela fechada à mão: só confere
  else { igJaAvisou = true;
    if (d.instagram !== "ok") toast(d.instagram === "cancelado" ? "Conexão com o Instagram cancelada." : "Não deu para conectar o Instagram." + (d.motivo ? " " + d.motivo : " Tente de novo."), d.instagram === "erro" ? 9000 : 2600); }
  const antes = igInfo().conectado;
  api("/api/eu").then(j => {
    euInfo = j;
    if (j.instagram && j.instagram.conectado && (!antes || d.instagram === "ok")){
      toast("Instagram conectado!"); Object.assign(IG, {resumo:null, metricas:null, posts:null, publico:null, coment:null, chave:{}});
      marcaPlataforma(); if (S.plat !== "ig") trocarPlataforma("ig"); else irPara("ig_geral");
    }
    render();
  }, () => {});
}
try{ new BroadcastChannel("bc-ig").onmessage = (ev) => igVoltou(ev.data); }catch(_){}
// ---------- suporte (chamados) ----------
let SUP = {itens:null, contato:"", err:null, aberto:null};
const SUP_ST = {aberto:["Aguardando o suporte","warn"], respondido:["Respondido",""], fechado:["Fechado","neutral"]};
let supVistos = {}; try{ supVistos = JSON.parse(store.get("bc.sup.vistos","{}")) || {}; }catch(_){}
const supNovo = (t) => t.status === "respondido" && (supVistos[t.id] || "") < (t.atualizado_em || "");
function supTemNovo(){ return (SUP.itens || []).some(supNovo); }
function supMarcar(){
  const novo = supTemNovo();
  const av = $("avatarBtn"); let d = av.querySelector(".dot"); if (novo && !d){ d = el("span","dot"); av.appendChild(d); } else if (!novo && d) d.remove();
  const sb = $("suporteBtn"); sb.textContent = "Suporte"; if (novo) sb.appendChild(el("span","dot"));
}
async function loadSuporte(){
  try{ const j = await api("/api/suporte"); SUP.itens = j.itens || []; SUP.contato = j.contato || ""; SUP.err = null; }
  catch(e){ SUP.err = e; if (!SUP.itens) SUP.itens = []; }
  supMarcar(); renderTabs(); if (S.tab === "suporte") renderSuporte();
}
function renderSuporte(){
  const box = $("supBox");
  if (document.activeElement && box.contains(document.activeElement) && /TEXTAREA|INPUT/.test(document.activeElement.tagName)) return;
  box.textContent = "";
  const c = el("div","card");
  c.innerHTML = '<h2>Fale com o suporte</h2><p class="explain">Dúvida, problema ou ideia: escreva aqui e a resposta aparece nesta tela (e com um ponto vermelho no seu avatar).</p>';
  const f = el("form","sup-form");
  const as = document.createElement("input"); as.maxLength = 120; as.placeholder = "Assunto (ex.: os números de ontem não aparecem)"; as.setAttribute("aria-label","Assunto");
  const tx = document.createElement("textarea"); tx.rows = 4; tx.maxLength = 4000; tx.placeholder = "Conte o que aconteceu ou o que você precisa"; tx.setAttribute("aria-label","Mensagem");
  const bt = el("button","btn primary","Enviar"); bt.type = "submit"; bt.style.alignSelf = "flex-start";
  const msg = el("p","explain");
  f.append(as, tx, bt, msg);
  f.onsubmit = async (e) => {
    e.preventDefault(); if (!as.value.trim() || !tx.value.trim()){ msg.textContent = "Escreva o assunto e a mensagem."; return; }
    bt.disabled = true;
    try{ const j = await api("/api/suporte", {method:"POST", json:{assunto:as.value, texto:tx.value}}); SUP.aberto = j.item.id; as.value = ""; tx.value = ""; toast("Chamado aberto. Avisamos aqui quando responderem."); document.activeElement.blur(); await loadSuporte(); }
    catch(err){ msg.textContent = errCopy(err); }
    finally{ bt.disabled = false; }
  };
  c.appendChild(f);
  if (SUP.contato){ const pc = el("p","explain","Urgente? Fale direto: "); pc.appendChild(contatoLinks(SUP.contato)); c.appendChild(pc); }
  box.appendChild(c);
  const l = el("div","card"); l.appendChild(el("h2","","Meus chamados"));
  if (SUP.itens === null) l.appendChild(el("div","empty","Carregando…"));
  else if (SUP.err && !SUP.itens.length) l.appendChild(el("div","empty", errCopy(SUP.err)));
  else if (!SUP.itens.length) l.appendChild(el("div","empty","Nenhum chamado ainda."));
  for (const t of SUP.itens || []){
    const d = el("div","sup-tk");
    const cab = el("button","sup-cab"); cab.type = "button"; cab.setAttribute("aria-expanded", String(SUP.aberto === t.id));
    const [rot, cls] = SUP_ST[t.status] || [t.status, "neutral"];
    cab.append(el("strong","", t.assunto), el("span","chip " + cls, rot), el("span","explain", new Date(t.atualizado_em).toLocaleString("pt-BR",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"})));
    if (supNovo(t)) cab.appendChild(el("span","chip bad","Nova resposta"));
    cab.onclick = () => { SUP.aberto = SUP.aberto === t.id ? null : t.id; if (SUP.aberto){ supVistos[t.id] = t.atualizado_em; store.set("bc.sup.vistos", JSON.stringify(supVistos)); supMarcar(); renderTabs(); } renderSuporte(); };
    d.appendChild(cab);
    if (SUP.aberto === t.id){
      for (const m of t.msgs || []){
        const b = el("div","sup-msg " + (m.de === "suporte" ? "suporte" : "cliente"));
        b.append(el("span","muted", (m.de === "suporte" ? "Suporte" : (m.autor || "Você")) + " · " + new Date(m.em).toLocaleString("pt-BR",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"})), el("p","", m.texto));
        d.appendChild(b);
      }
      const ta = document.createElement("textarea"); ta.rows = 3; ta.maxLength = 4000; ta.placeholder = t.status === "fechado" ? "Escreva para reabrir o chamado" : "Responder"; ta.setAttribute("aria-label","Resposta");
      const acts = el("div","row"); acts.style.justifyContent = "flex-start"; acts.style.gap = "8px";
      const env = el("button","btn primary","Enviar"); env.type = "button";
      const acao = async (a, corpo) => { try{ await api("/api/suporte/" + t.id + (a === "responder" ? "" : "/" + a), {method:"POST", json:corpo || {}}); ta.value = ""; document.activeElement.blur(); await loadSuporte(); }catch(e){ toast(errCopy(e)); } };
      env.onclick = () => { if (ta.value.trim()) acao("responder", {texto:ta.value}); };
      acts.appendChild(env);
      if (t.status !== "fechado"){ const fx = el("button","btn","Resolvido, pode fechar"); fx.type = "button"; fx.onclick = () => acao("fechar"); acts.appendChild(fx); }
      d.append(ta, acts);
    }
    l.appendChild(d);
  }
  box.appendChild(l);
}
setInterval(() => { if (euInfo && document.visibilityState === "visible") loadSuporte(); }, 120000);
buildCtas();
render();
{ const a = new URLSearchParams(location.search).get("agencia");
  const m = {expirou:"O link da agência expirou. Volte ao site da agência e clique no canal de novo.", pendente:"Este canal ainda não aprovou o pedido da agência.", sem_acesso:"Este canal não deu (ou tirou) o acesso da agência."}[a];
  if (m){ history.replaceState(null, "", "/"); setTimeout(() => toast(m, 7000), 300); } }
api("/api/eu").then(start, () => showLogin());

})();
