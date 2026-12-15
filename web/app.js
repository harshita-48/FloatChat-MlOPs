'use strict';

const $ = (id) => document.getElementById(id);
const state = { source: 'permanent', session: null, upload: null, catalog: null, busy: false, world: null,
  overview: null, discoveryMap: null, discovery: null, selected: null, pending: null,
  conversations: { permanent: [], upload: [] } };
const charts = new Set();
const nf = new Intl.NumberFormat('en');
const escapeHtml = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const label = (s) => ({temperature_c:'Temperature (°C)',mean_temperature_c:'Mean temperature (°C)',salinity_psu:'Salinity (PSU)',mean_salinity_psu:'Mean salinity (PSU)',pressure_dbar:'Pressure (dbar)',oxygen_umol_kg:'Oxygen (µmol/kg)',month:'Month',profile_time:'Time (UTC)',latitude:'Latitude (°N)',longitude:'Longitude (°E)'}[s] || s.replaceAll('_',' '));

function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function notice(message) { $('notice').textContent = message; $('notice').hidden = !message; }
function showError(error) { notice(error.message || 'Something went wrong. Please try again.'); }

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.session) headers.set('X-Session-ID', state.session.session_id);
  if (options.body && !(options.body instanceof Blob)) headers.set('Content-Type', 'application/json');
  const response = await fetch(path, {...options, headers});
  let data;
  try { data = await response.json(); } catch { throw new Error('The server returned an unreadable response. Is FloatChat running?'); }
  if (!response.ok) {
    if (response.status === 410) sessionStorage.removeItem('floatchat-session');
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Please check your input and try again.');
  }
  return data;
}

function updateEngine() {
  const enabled = state.session?.ai_enabled;
  $('engine-status').textContent = enabled ? 'Groq configured' : 'Example mode';
  $('ai-dot').classList.toggle('connected', !!enabled);
  $('settings-status').textContent = enabled ? 'A key is configured. It will be verified when you ask a question.' : 'No key connected. Example questions still run real database queries.';
  $('model').value = state.session?.model || 'openai/gpt-oss-120b';
}

function setBusy(busy) {
  state.busy = busy;
  const noData = state.source === 'upload' && !state.upload;
  for (const id of ['remove-upload','new-chat','permanent-source','upload-source','search-button','clear-selection','retry-download']) $(id).disabled = busy;
  for (const id of ['send-button','anomaly-button','question']) $(id).disabled = busy || noData;
  $('upload-button').disabled = busy || !state.pending;
  $('file-scope').disabled = busy || !state.selected?.choice_id;
  document.querySelectorAll('.suggestion').forEach((el) => el.disabled = busy || noData);
  document.querySelectorAll('.float-result,#region-form input,#region-form select').forEach((el) => el.disabled = busy);
}

function sourceName() { return state.source === 'permanent' ? 'Permanent collection' : (state.upload?.filename || 'Temporary workspace · no file loaded'); }

function sourceUI() {
  const upload = state.source === 'upload';
  $('permanent-source').classList.toggle('active', !upload);
  $('upload-source').classList.toggle('active', upload);
  $('permanent-source').setAttribute('aria-pressed', String(!upload));
  $('upload-source').setAttribute('aria-pressed', String(upload));
  $('source-banner').classList.toggle('upload-mode', upload);
  $('source-badge').textContent = upload ? 'TEMPORARY' : 'PERMANENT';
  $('source-description').textContent = upload ? (state.upload ? `Questions use only ${state.upload.filename}.` : 'Select a float and click Upload to start a temporary conversation.') : 'Questions use only the permanent Argo collection.';
  $('composer-source').textContent = `◉ ${sourceName()}`;
  $('upload-name').textContent = state.upload?.filename || 'Find a float. Upload its data.';
  $('upload-detail').hidden = !upload || !state.upload;
  $('active-filename').textContent = state.upload ? `Active file · ${state.upload.filename}` : '';
  $('upload-size').textContent = state.upload ? `${nf.format(state.upload.stats.observations)} measurements · ${dateRange(state.upload.stats.start_date,state.upload.stats.end_date)} · memory only` : '';
  $('discovery-panel').hidden = !upload;
  $('collection-panel').hidden = upload && !state.upload;
  $('suggestion-section').hidden = upload && !state.upload;
  $('map-title').textContent = upload ? 'Your file, on the map' : 'Your collection, on the map';
  $('question').placeholder = upload ? (state.upload ? 'Ask about this file only…' : 'Select a float and Upload its data first…') : 'Ask about the permanent collection…';
  $('messages').replaceChildren(...state.conversations[state.source]);
  $('welcome').hidden = state.conversations[state.source].length > 0;
  setBusy(state.busy);
  requestAnimationFrame(() => charts.forEach((chart) => { if (!chart.isDisposed() && chart.getDom().isConnected) chart.resize(); }));
}

async function switchSource(source) {
  if (state.busy) return;
  state.source = source;
  sourceUI();
  notice('');
  await loadOverview();
  if (source === 'upload') renderDiscoveryMap();
}

function chartFor(container) {
  const chart = echarts.init(container, null, {renderer:'svg'});
  charts.add(chart);
  const observer = new ResizeObserver(() => { if (!chart.isDisposed() && container.isConnected) chart.resize(); });
  observer.observe(container);
  chart.disposeObserver = () => observer.disconnect();
  return chart;
}

function disposeWithin(container) {
  for (const chart of charts) {
    if (container.contains(chart.getDom())) { chart.disposeObserver?.(); chart.dispose(); charts.delete(chart); }
  }
}

function mapOption(points, overview = false) {
  const data = points.filter((p) => Number.isFinite(p.latitude) && Number.isFinite(p.longitude)).map((p) => ({
    name: String(p.float_id || 'Profile'), value:[p.longitude,p.latitude,p.mean_temperature_c],
    time: p.profile_time || 'Time unavailable'
  }));
  const meanLon = data.length ? data.reduce((s,p) => s+p.value[0],0)/data.length : 65;
  const meanLat = data.length ? data.reduce((s,p) => s+p.value[1],0)/data.length : -5;
  return { backgroundColor:'#f2f6f4', animation:false,
    tooltip:{trigger:'item',confine:true,backgroundColor:'#234552',borderWidth:0,textStyle:{color:'#fffaf1',fontSize:15},
      formatter:(p) => p.seriesType === 'scatter' ? `<b>Float ${escapeHtml(p.name)}</b><br>${escapeHtml(p.data.time)}<br>${p.value[1].toFixed(3)}° N, ${p.value[0].toFixed(3)}° E` : ''},
    geo:{map:'world',roam:true,center:[meanLon,meanLat],zoom:overview ? 1.55 : 1.35,
      scaleLimit:{min:1,max:18},layoutCenter:['50%','50%'],layoutSize:'115%',
      itemStyle:{areaColor:'#d9e5df',borderColor:'#9db6b1',borderWidth:.65},
      emphasis:{disabled:true},label:{show:false}},
    series:[{type:'scatter',coordinateSystem:'geo',data,symbolSize:overview ? 5 : 7,
      itemStyle:{color:'#4c9993',opacity:.78,borderColor:'#fff',borderWidth:.6},emphasis:{scale:2}}]
  };
}

async function loadOverview() {
  const source = state.source;
  if (source === 'upload' && !state.upload) return;
  const data = await api(`/api/overview?source=${source}`);
  if (source !== state.source) return;
  const stats = data.stats;
  if (source === 'permanent' && state.catalog) {
    state.catalog.stats = stats;
    $('collection-count').textContent = `${nf.format(stats.observations)} observations`;
  }
  $('stat-observations').textContent = nf.format(stats.observations);
  $('stat-profiles').textContent = nf.format(stats.profiles);
  $('stat-floats').textContent = nf.format(stats.floats);
  $('stat-coverage').textContent = dateRange(stats.start_date,stats.end_date);
  $('map-caption').textContent = data.points.length ? `${nf.format(data.points.length)} profile locations shown · quality flags 1 & 2` : 'No valid profile positions available in this source';
  if (state.world && window.echarts) {
    if (!state.overview) state.overview = chartFor($('overview-map'));
    state.overview.setOption(mapOption(data.points,true),true);
  }
}

function buildSuggestions() {
  const definitions = [
    ['Show temperature by pressure','Temperature, from surface to deep','Discover the shape of a temperature profile','≈'],
    ['Where are the floats?','Put the observations on the map','See where the floats have been','⌖'],
    ['Show monthly average temperature','Follow temperature over time','Explore monthly changes in the collection','↗'],
    ['Compare temperature and salinity','A closer look at water properties','Compare temperature with salinity','⋈']
  ];
  $('suggestions').replaceChildren(...definitions.map(([question,title,description,icon]) => {
    const button = node('button','suggestion');
    const text = node('span'); text.append(node('strong','',title),node('small','',description));
    button.append(node('span','',icon),text,node('span','','↗'));
    button.addEventListener('click',() => submitQuestion(question));
    return button;
  }));
}

function appendMessage(el) {
  const items = state.conversations[state.source];
  items.push(el);
  while (items.length > 40) { const old = items.shift(); disposeWithin(old); old.remove(); }
  $('welcome').hidden = true;
  $('messages').append(el);
}

function csvDownload(result) {
  const cell = (value) => {
    let s = value == null ? '' : String(value);
    if (typeof value === 'string' && /^[=+\-@\t\r]/.test(s)) s = "'" + s;
    return '"' + s.replaceAll('"','""') + '"';
  };
  const text = [result.columns.map(cell).join(','),...result.rows.map((row) => result.columns.map((c) => cell(row[c])).join(','))].join('\r\n');
  const url = URL.createObjectURL(new Blob(['\uFEFF'+text],{type:'text/csv;charset=utf-8'}));
  const link = node('a');link.href=url;link.download='floatchat-results.csv';document.body.append(link);link.click();link.remove();
  setTimeout(() => URL.revokeObjectURL(url),5000);
}

function renderPlot(container,result) {
  const type = result.chart.type;
  if (type === 'anomaly') { renderAnomalyPlot(container,result);return; }
  if (!result.rows.length || type === 'none') { container.append(node('p','no-chart','This result is best explored in the table.'));return; }
  if (type === 'map') {
    if (!state.world) { container.append(node('p','no-chart','Map assets could not be loaded. Locations are available in the table.'));return; }
    chartFor(container).setOption(mapOption(result.rows));return;
  }
  const cols = result.columns;
  const numeric = cols.filter((c) => result.rows.some((r) => Number.isFinite(r[c])) && !['samples','count','cycle_number','level_index'].includes(c));
  let x = cols.includes(result.chart.x) ? result.chart.x : null;
  let y = cols.includes(result.chart.y) ? result.chart.y : null;
  if (type === 'profile') {
    y = cols.includes('pressure_dbar') ? 'pressure_dbar' : y;
    x = x && x !== y ? x : numeric.find((c) => c !== y);
  } else if (type === 'scatter') { x ||= numeric[0]; y ||= numeric.find((c) => c !== x); }
  else { x ||= cols.find((c) => !numeric.includes(c) && !['samples'].includes(c)) || cols[0];y ||= numeric.find((c) => c !== x); }
  if (!x || !y) { container.append(node('p','no-chart','No compatible chart columns were returned. View the table for the full result.'));return; }
  const category = type !== 'profile' && type !== 'scatter';
  const rows = result.rows.filter((r) => r[x] !== null && Number.isFinite(r[y]) && (category || Number.isFinite(r[x])));
  if (!rows.length) { container.append(node('p','no-chart','No valid measurements match the requested filters.'));return; }
  const option = {animation:false,color:['#3f8b87'],textStyle:{fontFamily:'Segoe UI,sans-serif',fontSize:14,color:'#536e77'},
    grid:{left:67,right:35,top:37,bottom:67},
    tooltip:{trigger:type === 'scatter' ? 'item':'axis',renderMode:'richText',confine:true,valueFormatter:(v) => typeof v === 'number' ? v.toLocaleString(undefined,{maximumFractionDigits:3}):v},
    xAxis:{type:category?'category':'value',name:label(x),nameLocation:'middle',nameGap:38,
      data:category?rows.map((r)=>r[x]):undefined,scale:true,axisLine:{lineStyle:{color:'#d4dfda'}},axisLabel:{color:'#8a9e9c'},splitLine:{lineStyle:{color:'#eff2ed'}}},
    yAxis:{type:'value',name:label(y),nameGap:18,inverse:type==='profile',scale:true,
      axisLabel:{color:'#8a9e9c'},splitLine:{lineStyle:{color:'#eaf0e9'}}},
    series:[{name:label(y),type:type==='scatter'?'scatter':type==='bar'?'bar':'line',
      data:rows.map((r)=>category?r[y]:[r[x],r[y]]),symbolSize:type==='scatter'?7:4,
      showSymbol:rows.length<35,lineStyle:{width:2},itemStyle:{opacity:.85},barMaxWidth:28}]
  };
  chartFor(container).setOption(option);
}

function renderAnomalyPlot(container,result) {
  const points=result.chart.points;
  if(!points.length){container.append(node('p','no-chart','Insufficient comparable data for a chart. Check the assessment notes.'));return;}
  const unit=result.chart.unit;
  const values=points.flatMap((r)=>[r.value,r.expected_value]);
  const low=Math.min(...values),high=Math.max(...values),padding=Math.max((high-low)*.05,.01);
  const series=[false,true].map((flagged)=>({
    name:flagged?'Potential anomalies':'Assessed comparison sample',type:'scatter',
    symbol:flagged?'diamond':'circle',symbolSize:flagged?9:5,
    itemStyle:{color:flagged?'#b46740':'#6ca5a0',opacity:flagged?.9:.45},
    data:points.filter((r)=>r.flagged===flagged).map((r)=>({value:[r.expected_value,r.value],record:r}))
  }));
  series.push({name:'Observed = expected',type:'line',symbol:'none',silent:true,
    itemStyle:{color:'#9baaa6'},lineStyle:{color:'#9baaa6',type:'dashed',width:1},data:[[low-padding,low-padding],[high+padding,high+padding]]});
  chartFor(container).setOption({animation:false,textStyle:{fontFamily:'Segoe UI,sans-serif',fontSize:14},
    legend:{type:'scroll',top:8,left:12,right:12,textStyle:{fontSize:14,color:'#536e77'}},grid:{left:75,right:32,top:55,bottom:65},
    tooltip:{trigger:'item',renderMode:'richText',confine:true,formatter:(p)=>{
      const r=p.data.record;if(!r)return '';
      return `Float ${r.float_id}\n${r.profile_time||'Time unavailable'}\nPressure: ${r.pressure_dbar.toFixed(1)} dbar\nObserved: ${r.value.toFixed(4)} ${unit}\nExpected: ${r.expected_value.toFixed(4)} ${unit}\nScore: ${r.score.toFixed(2)}\n${r.flagged?'Potential anomaly':'Not flagged by this method'}`;
    }},
    xAxis:{type:'value',name:`Expected (${unit})`,nameLocation:'middle',nameGap:35,scale:true,splitLine:{lineStyle:{color:'#eff2ed'}}},
    yAxis:{type:'value',name:`Observed (${unit})`,scale:true,splitLine:{lineStyle:{color:'#eff2ed'}}},series});
}

function renderResult(result) {
  const message = node('article','message assistant-message');
  const heading = node('div','answer-heading');
  heading.append(node('span','answer-mark','∿'),node('strong','','FloatChat'),node('small','',result.kind==='clarification'?'FOLLOW-UP NEEDED':result.engine==='anomaly'?'LOCAL ANOMALY CHECK':result.engine==='groq'?'GROQ · QUERY EXECUTED':'EXAMPLE QUERY · REAL DATA'));
  message.append(heading,node('div','answer-text',result.answer));
  if (result.kind !== 'result') return message;
  message.append(node('div','answer-source',`◉ ${result.source_label} · ${result.source==='upload'?'Temporary file only':'Permanent collection'}`));
  if(result.anomaly){
    const metrics=node('div','anomaly-metrics');
    [['Assessed',result.anomaly.assessed],['Potential anomalies',result.anomaly.flagged],['Not assessed',result.anomaly.unassessed]].forEach(([title,value])=>{
      const item=node('div');item.append(node('strong','',nf.format(value)),node('span','',title));metrics.append(item);
    });message.append(metrics);
    message.append(node('p','anomaly-unit',`Analysis unit: ${result.anomaly.record_kind}. Threshold: |score| > ${result.anomaly.options.threshold}.`));
  }
  const card = node('div','result-card'), tabs = node('div','result-tabs');
  const plot = node('div','result-chart'), tableWrap=node('div','result-table'),sql=node('pre','sql-panel',result.sql);
  if(result.sql_parameters) sql.textContent+=`\n\n-- Bound parameters (in order): ${JSON.stringify(result.sql_parameters)}\n-- This SQL selects analysis data. Scores are computed locally after selection.`;
  plot.setAttribute('role','img');plot.setAttribute('aria-label','Visualization of this query result');
  const table=node('table'),thead=node('thead'),tr=node('tr'),tbody=node('tbody');
  const columnLabel=(c)=>result.anomaly&&['value','expected_value','deviation','lower_bound','upper_bound'].includes(c)?`${label(c)} (${result.chart.unit})`:label(c);
  result.columns.forEach((c)=>{const th=node('th','',columnLabel(c));th.scope='col';tr.append(th);});thead.append(tr);
  result.rows.forEach((row)=>{const tr=node('tr');result.columns.forEach((c)=>tr.append(node('td','',row[c]===null?'—':typeof row[c]==='number'?row[c].toLocaleString(undefined,{maximumFractionDigits:4}):row[c])));tbody.append(tr);});
  table.append(thead,tbody);tableWrap.append(table);
  if (!result.rows.length) tableWrap.append(node('p','no-chart',result.anomaly?(result.anomaly.assessed?"No assessed records met this method's flagging criteria.":'Insufficient comparable data; no records were classified.'):'No matching rows. Try another date or region.'));
  const panels={Visualization:plot,Table:tableWrap,SQL:sql};
  const mapPoints=result.anomaly?result.rows.filter((r)=>Number.isFinite(r.latitude)&&Number.isFinite(r.longitude)):[];
  const flagMap=mapPoints.length&&state.world?node('div','result-chart'):null;
  if(flagMap){panels['Flag map']=flagMap;flagMap.setAttribute('role','img');flagMap.setAttribute('aria-label','Locations of displayed potential anomalies');}
  let mapPlotted=false;
  let plotted=false;
  const initial=result.chart.type==='none'||(!result.rows.length&&!result.chart.points?.length)?'Table':'Visualization';
  Object.entries(panels).forEach(([name,panel])=>{
    panel.hidden=name!==initial;
    const button=node('button',name===initial?'active':'',name);
    button.setAttribute('aria-pressed',String(name===initial));
    button.addEventListener('click',()=>{
      Object.values(panels).forEach((p)=>p.hidden=p!==panel);
      [...tabs.querySelectorAll('button')].forEach((b)=>{b.classList.toggle('active',b===button);b.setAttribute('aria-pressed',String(b===button));});
      if (name==='Visualization') {if(!plotted){renderPlot(plot,result);plotted=true;}charts.forEach((c)=>{if(c.getDom()===plot)c.resize();});}
      if(name==='Flag map'){
        if(!mapPlotted){const option=mapOption(mapPoints);option.series[0].itemStyle.color='#b46740';chartFor(flagMap).setOption(option);mapPlotted=true;}
        charts.forEach((c)=>{if(c.getDom()===flagMap)c.resize();});
      }
    });tabs.append(button);
  });
  const download=node('button','download-button','↓ Export CSV');download.addEventListener('click',()=>csvDownload(result));tabs.append(download);
  const countText=result.anomaly?`${nf.format(result.rows.length)} of ${nf.format(result.anomaly.flagged)} candidates displayed / exported`:`${nf.format(result.rows.length)} result rows${result.truncated?' · capped at 500 rows':''}`;
  card.append(tabs,...Object.values(panels),node('div','result-caption',`${countText} · ${((result.elapsed_ms||0)/1000).toFixed(1)}s · Quality-controlled measurements`));
  message.append(card);
  const details=[...(result.assumptions||[]),...(result.warnings||[])];
  if(details.length){const disclosure=node('details','assumptions');disclosure.append(node('summary','',`Reading this result · ${details.length} notes`));const ul=node('ul');details.forEach((s)=>ul.append(node('li','',s)));disclosure.append(ul);message.append(disclosure);}
  if(initial==='Visualization')requestAnimationFrame(()=>{renderPlot(plot,result);plotted=true;});
  return message;
}

async function submitQuestion(question,anomalyOptions=null) {
  question=question.trim();if(!question||state.busy)return;
  if(state.source==='upload'&&!state.upload){notice('Select a float and click Upload first. The permanent collection is separate.');return;}
  notice('');setBusy(true);$('question').value='';$('question').style.height='auto';
  const user=node('div','message user-message');user.append(node('p','',question));appendMessage(user);
  const isAnomaly=anomalyOptions||/^find (temperature|salinity) (anomalies|spikes)[.!?]?$/i.test(question);
  const thinking=node('div','thinking',isAnomaly?'Checking comparable readings in the selected source…':state.session.ai_enabled?'Reading your question and querying the selected source…':'Running the example query on your selected source…');$('messages').append(thinking);
  thinking.scrollIntoView({block:'center',behavior:'smooth'});
  try{
    const request={source:state.source,upload_id:state.source==='upload'?state.upload?.id:null};
    const result=await api(anomalyOptions?'/api/anomalies':'/api/chat',{method:'POST',body:JSON.stringify(anomalyOptions?{...request,options:anomalyOptions}:{...request,question})});
    thinking.remove();const answer=renderResult(result);appendMessage(answer);answer.scrollIntoView({block:'start',behavior:'smooth'});
  }catch(error){thinking.remove();const el=node('div','message error-text',error.message);appendMessage(el);}
  finally{setBusy(false);$('question').focus({preventScroll:true});}
}

function section(title,text){const el=node('section','data-section');el.append(node('h3','',title),node('p','',text));return el;}
function showData(examplesOnly=false){
  const info=$('data-info');info.replaceChildren();
  if(!examplesOnly){
    info.append(section('Two sources. One clear boundary.','The permanent collection contains files imported by an administrator. In the temporary workspace, choose a region and float to download a file, then click Upload. Until Upload, your active file is unchanged. Temporary files are kept only in memory and are removed when you clear or replace them, end the session, the server restarts, or after '+state.session.session_minutes+' minutes of inactivity.'));
    info.append(section('What the measurements mean','Each row is a pressure level within an Argo profile. Adjusted values are selected for A/D data; raw values for R data. Measurements, positions and timestamps require quality flag 1 or 2. Rejected or missing values are null, not zero. Raw oxygen is excluded. Pressure is in dbar, not depth in metres.'));
    info.append(section('Coverage and limitations','This is a starter collection of real Argo observations, not the entire global archive. Averages are observation-weighted unless the query explicitly says otherwise. File support covers standard Argo core and synthetic profile files, not arbitrary gridded NetCDF, trajectory or metadata files.'));
    const files=node('section','data-section');files.append(node('h3','','Permanent imports'));const ul=node('ul','data-files');
    state.catalog.files.forEach((f)=>{const li=node('li');if(f.origin.startsWith('https://data-argo.ifremer.fr/')){const a=node('a','',f.filename);a.href=f.origin;a.target='_blank';a.rel='noreferrer';li.append(a);}else li.append(document.createTextNode(f.filename));li.append(document.createTextNode(` · ${nf.format(f.rows)} rows`));ul.append(li);});files.append(ul);info.append(files);
    const attr=section('Data credit','These data were collected and made freely available by the International Argo Program and the national programs that contribute to it.');const link=node('a','','Argo dataset DOI ↗');link.href='https://doi.org/10.17882/42182';link.target='_blank';link.rel='noreferrer';attr.append(link);info.append(attr);
  }
  const examples=node('div','example-list');examples.append(node('h3','','Try an example question'));
  state.catalog.examples.forEach((q)=>{const b=node('button','',q);b.addEventListener('click',()=>{$('data-dialog').close();submitQuestion(q);});examples.append(b);});info.append(examples);
  if(!examplesOnly){const end=node('button','primary-button','End session & clear temporary data');end.style.marginTop='24px';end.addEventListener('click',async()=>{try{await api('/api/session',{method:'DELETE'});sessionStorage.removeItem('floatchat-session');location.reload();}catch(e){showError(e);$('data-dialog').close();}});info.append(end);}
  $('data-dialog').showModal();
}

const dateFormatter = new Intl.DateTimeFormat('en-GB',{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'});
function displayDate(value){return value && Number.isFinite(Date.parse(value)) ? dateFormatter.format(new Date(value)) : 'Date unavailable';}
function dateRange(start,end){return start && end ? `${displayDate(start)} – ${displayDate(end)}` : 'No valid dates';}
function coordinates(lat,lon){return `${Math.abs(lat).toFixed(2)}° ${lat<0?'S':'N'}, ${Math.abs(lon).toFixed(2)}° ${lon<0?'W':'E'}`;}
function regionValues(){return {latitude:Number($('search-latitude').value),longitude:Number($('search-longitude').value),radius_km:Number($('search-radius').value),start_date:$('search-start').value,end_date:$('search-end').value};}

function clearLocalSelection(){
  state.pending=null;state.selected=null;$('selected-float').hidden=true;
  document.querySelectorAll('.float-result').forEach(b=>b.classList.remove('active'));
  setBusy(state.busy);
}
function regionChanged(){
  clearLocalSelection();state.discovery=null;$('float-results').replaceChildren();
  $('discovery-status').textContent='Area or dates changed. Click Find floats to update the results.';
  renderDiscoveryMap();
}
function renderDiscoveryMap(reset=false){
  if(!state.world||!window.echarts||state.source!=='upload')return;
  const region=regionValues();
  $('region-caption').textContent=`Within ${region.radius_km} km of ${coordinates(region.latitude,region.longitude)} · ${dateRange(region.start_date,region.end_date)}.`;
  if(!state.discoveryMap){
    state.discoveryMap=chartFor($('discovery-map'));
    const base=mapOption([]);base.geo.center=[55,5];base.geo.zoom=1.15;
    state.discoveryMap.setOption(base,true);
    let down=null,dragged=false;
    state.discoveryMap.getZr().on('mousedown',e=>{down=[e.offsetX,e.offsetY];dragged=false;});
    state.discoveryMap.getZr().on('mousemove',e=>{if(down&&Math.hypot(e.offsetX-down[0],e.offsetY-down[1])>5)dragged=true;});
    state.discoveryMap.getZr().on('click',e=>{
      if(state.busy||dragged)return;
      const pixel=[e.offsetX,e.offsetY];
      // Handle marker selection before a background click. Replacing the series
      // during ECharts' own click dispatch can invalidate its event target.
      let nearest=null,nearestDistance=13;
      for(const f of state.discovery?.floats||[]){
        const p=state.discoveryMap.convertToPixel({geoIndex:0},[f.longitude,f.latitude]);
        const distance=Math.hypot(p[0]-pixel[0],p[1]-pixel[1]);
        if(distance<nearestDistance){nearest=f;nearestDistance=distance;}
      }
      if(nearest){queueMicrotask(()=>selectFloat(nearest.choice_id));return;}
      if(!state.discoveryMap.containPixel({geoIndex:0},pixel))return;
      const pos=state.discoveryMap.convertFromPixel({geoIndex:0},pixel);
      if(!pos||!pos.every(Number.isFinite)||Math.abs(pos[1])>90)return;
      $('search-latitude').value=pos[1].toFixed(4);
      $('search-longitude').value=(((pos[0]+180)%360+360)%360-180).toFixed(4);
      queueMicrotask(regionChanged);
    });
  }
  const options={series:[],tooltip:{trigger:'item',confine:true,formatter:p=>{
    if(p.seriesName==='Matching floats')return `<b>Float ${escapeHtml(p.name)}</b><br>Observed here: ${escapeHtml(displayDate(p.data.time))}<br>${escapeHtml(coordinates(p.value[1],p.value[0]))}`;
    if(p.seriesName==='Selected observations')return `Recorded: ${escapeHtml(displayDate(p.data.time))}`;
    return 'Selected search area';
  }}};
  if(reset)options.geo={center:[55,5],zoom:1.15};
  const ring=[];const lat=region.latitude*Math.PI/180,lon=region.longitude*Math.PI/180,d=region.radius_km/6371.0088;
  for(let i=0;i<=80;i++){
    const bearing=i/80*2*Math.PI;
    const a=Math.asin(Math.sin(lat)*Math.cos(d)+Math.cos(lat)*Math.sin(d)*Math.cos(bearing));
    const b=lon+Math.atan2(Math.sin(bearing)*Math.sin(d)*Math.cos(lat),Math.cos(d)-Math.sin(lat)*Math.sin(a));
    ring.push([((b*180/Math.PI+180)%360+360)%360-180,a*180/Math.PI]);
  }
  const segments=[];for(let i=1;i<ring.length;i++)if(Math.abs(ring[i][0]-ring[i-1][0])<180)segments.push({coords:[ring[i-1],ring[i]]});
  options.series.push({type:'lines',coordinateSystem:'geo',silent:true,lineStyle:{color:'#b56b39',width:2,opacity:.8},data:segments},
    {name:'Search center',type:'scatter',coordinateSystem:'geo',symbol:'cross',symbolSize:12,itemStyle:{color:'#b56b39'},data:[{value:[region.longitude,region.latitude]}]},
    {name:'Matching floats',type:'scatter',coordinateSystem:'geo',symbolSize:13,itemStyle:{color:'#245c4b',borderColor:'#fffaf1',borderWidth:2},
      data:(state.discovery?.floats||[]).map(f=>({name:f.float_id,value:[f.longitude,f.latitude],time:f.last_observed,choice_id:f.choice_id}))},
    {name:'Selected observations',type:'scatter',coordinateSystem:'geo',symbolSize:6,itemStyle:{color:'#527f9b'},
      data:(state.selected?.track||[]).map(p=>({value:[p.longitude,p.latitude],time:p.profile_time}))});
  state.discoveryMap.setOption(options,{replaceMerge:['series']});state.discoveryMap.resize();
}

async function searchFloats(event){
  event.preventDefault();if(state.busy)return;
  const region=regionValues();
  if(region.start_date>region.end_date){$('discovery-status').textContent='The start date must come before the end date.';return;}
  clearLocalSelection();state.discovery=null;$('float-results').replaceChildren();renderDiscoveryMap();
  setBusy(true);$('discovery-status').textContent='Searching the public Argo catalogue… This can take a minute.';
  try{
    const result=await api('/api/discovery/search',{method:'POST',body:JSON.stringify(region)});
    state.discovery=result;
    $('discovery-status').textContent=result.total_floats ? `${nf.format(result.total_floats)} floats · ${nf.format(result.matching_profiles)} matching profile files · observed ${dateRange(result.first_observed,result.last_observed)}. ${result.limited?'Showing the 50 nearest floats. ':''}Catalogue checked ${displayDate(result.checked_at)}.` : 'No recorded profiles match this area and date range. Try a wider radius or different dates.';
    for(const f of result.floats){
      const button=node('button','float-result');button.dataset.choiceId=f.choice_id;
      button.append(node('strong','',`Float ${f.float_id}`),node('span','',`Observed here: ${displayDate(f.last_observed)}`),
        node('span','',`${coordinates(f.latitude,f.longitude)} · ${f.matching_profiles} matching profile files`),
        node('span','',`${dateRange(f.first_observed,f.last_observed)} · nearest ${f.nearest_km} km`));
      button.addEventListener('click',()=>selectFloat(f.choice_id));$('float-results').append(button);
    }
    renderDiscoveryMap();
  }catch(error){$('discovery-status').textContent=error.message;}
  finally{setBusy(false);}
}

async function selectFloat(choiceId){
  if(state.busy)return;
  const selected=state.discovery?.floats.find(f=>f.choice_id===choiceId);if(!selected)return;
  state.selected=selected;state.pending=null;$('selected-float').hidden=false;
  $('selected-title').textContent=`Float ${selected.float_id}`;
  $('selected-observation').textContent=`Last observed in this search: ${displayDate(selected.last_observed)} at ${coordinates(selected.latitude,selected.longitude)}.`;
  $('selected-region-dates').textContent=`${selected.matching_profiles} profile files in this area · ${dateRange(selected.first_observed,selected.last_observed)}. Blue points show up to 100 matching observations, not a live position.`;
  document.querySelectorAll('.float-result').forEach(b=>b.classList.toggle('active',b.dataset.choiceId===choiceId));
  renderDiscoveryMap();$('selected-float').scrollIntoView({block:'nearest',behavior:'smooth'});
  await prepareSelected();
}

async function prepareSelected(){
  if(state.busy||!state.selected?.choice_id)return;
  state.pending=null;$('prepared-details').replaceChildren();$('retry-download').hidden=true;
  const scope=$('file-scope').value;
  $('file-scope-note').textContent=scope==='float'?'Full history can include other regions and dates.':'This file covers the latest matching observation. It may contain more than one profile.';
  setBusy(true);$('prepare-status').textContent='Downloading and checking the Argo file…';
  try{
    state.pending=await api('/api/discovery/prepare',{method:'POST',body:JSON.stringify({choice_id:state.selected.choice_id,scope})});
    renderPrepared();
  }catch(error){$('prepare-status').textContent=error.message;$('retry-download').hidden=false;}
  finally{setBusy(false);}
}
function renderPrepared(){
  if(!state.pending)return;
  const p=state.pending,s=p.stats;
  $('selected-float').hidden=false;$('prepared-details').replaceChildren();
  $('prepare-status').textContent='File ready. Click Upload to use it in your temporary workspace.';
  $('prepared-details').append(node('strong','',p.filename));
  const dl=node('dl');
  for(const [key,value] of [['Usable file dates',dateRange(s.start_date,s.end_date)],['Contents',`${nf.format(s.profiles)} profiles · ${nf.format(s.observations)} measurements`],['Location coverage',s.min_latitude==null?'No quality-controlled positions':`${coordinates(s.min_latitude,s.min_longitude)} to ${coordinates(s.max_latitude,s.max_longitude)}`]])dl.append(node('dt','',key),node('dd','',value));
  $('prepared-details').append(dl);
  if(p.warnings.length)$('prepared-details').append(node('p','small-note',p.warnings.join(' ')));
}
async function activatePrepared(){
  if(state.busy||!state.pending)return;
  setBusy(true);
  try{
    state.upload=await api('/api/discovery/upload',{method:'POST',body:JSON.stringify({ready_id:state.pending.id})});
    state.pending=null;$('selected-float').hidden=true;
    state.conversations.upload.forEach(disposeWithin);state.conversations.upload=[];state.source='upload';sourceUI();await loadOverview();runGlobalLatest();
    notice(`Uploaded ${state.upload.filename}. Questions and anomaly checks now use only this temporary file.`);
    $('notice').scrollIntoView({block:'center',behavior:'smooth'});
  }catch(error){showError(error);}
  finally{setBusy(false);}
}
function initDiscovery(){
  const end=new Date(),start=new Date();start.setUTCFullYear(end.getUTCFullYear()-1);
  $('search-end').value=end.toISOString().slice(0,10);$('search-start').value=start.toISOString().slice(0,10);
  $('region-form').addEventListener('submit',searchFloats);
  document.querySelectorAll('#region-form input,#region-form select').forEach(el=>el.addEventListener('change',regionChanged));
  $('file-scope').addEventListener('change',prepareSelected);$('retry-download').addEventListener('click',prepareSelected);
  $('reset-map').addEventListener('click',()=>renderDiscoveryMap(true));
  $('clear-selection').addEventListener('click',async()=>{if(state.busy)return;setBusy(true);try{await api('/api/discovery/selection',{method:'DELETE'});clearLocalSelection();renderDiscoveryMap();}catch(e){showError(e);}finally{setBusy(false);}});
  if(state.pending){
    $('selected-title').textContent=`Float ${state.pending.provenance.float_id}`;
    $('selected-observation').textContent='Your previously prepared file is ready.';
    $('selected-region-dates').textContent=`Prepared from a search matching ${dateRange(state.pending.provenance.region_first_observed,state.pending.provenance.region_last_observed)}.`;
    $('file-scope').value=state.pending.provenance.scope;renderPrepared();
  }
}

async function init(){
  buildSuggestions();
  setBusy(true);
  try{
    const saved=sessionStorage.getItem('floatchat-session');
    if(saved){state.session={session_id:saved};try{state.session=await api('/api/session');}catch{state.session=null;}}
    if(!state.session)state.session=await api('/api/session',{method:'POST'});
    sessionStorage.setItem('floatchat-session',state.session.session_id);state.upload=state.session.upload;state.pending=state.session.pending;
    updateEngine();
    const [catalog,world]=await Promise.all([api('/api/catalog'),fetch('/vendor/world.geojson').then((r)=>r.json()).catch(()=>null)]);
    state.catalog=catalog;state.world=world;
    if(world&&window.echarts){world.features.forEach((f)=>f.properties.name=f.properties.NAME||f.properties.ADMIN||f.properties.name);echarts.registerMap('world',world);}
    $('collection-count').textContent=`${nf.format(catalog.stats.observations)} observations`;
    initDiscovery();
    sourceUI();await loadOverview();runGlobalLatest();
  }catch(error){showError(error);$('engine-status').textContent='Connection issue';}
  finally{setBusy(false);}
}

async function runGlobalLatest(){
  const out=$('global-latest-output'), status=$('global-latest-status'), button=$('global-latest-refresh');
  button.disabled=true;status.textContent='Checking the global Argo catalogue and retrieving the newest usable profile…';
  out.textContent='Loading actual temperature and pressure measurements…';
  try{
    const d=await api('/api/global-latest');
    const rows=d.measurements||[];
    const metric=(v,u)=>v==null?'—':`${Number(v).toFixed(3)} ${u}`;
    const exact=rows.find(r=>r.temperature_c!=null&&r.pressure_dbar!=null);
    out.innerHTML=`<div class="global-latest-metrics"><div><span>Float ID</span><strong>${escapeHtml(d.float_id)}</strong></div><div><span>Profile observation time (UTC)</span><strong>${escapeHtml(prettyDate(d.profile_time))}</strong></div><div><span>Valid paired readings</span><strong>${nf.format(rows.length)}</strong></div></div>
      ${exact?`<div class="exact-reading-grid global-exact-grid"><section class="exact-reading-card exact-temperature"><span>EXACT TEMPERATURE</span><strong>${Number(exact.temperature_c).toFixed(3)} °C</strong><small>Argo measured value</small></section><section class="exact-reading-card exact-pressure"><span>EXACT PRESSURE</span><strong>${Number(exact.pressure_dbar).toFixed(2)} dbar</strong><small>Same measurement level as the temperature</small></section></div>`:'<p class="lab-footnote">No valid paired temperature and pressure reading was returned for this profile.</p>'}
      <div class="global-latest-meta">${renderKV([['Latitude',`${Number(d.latitude).toFixed(3)}°`],['Longitude',`${Number(d.longitude).toFixed(3)}°`],['Cycle number',d.cycle_number??'—'],['Pressure QC',exact?.pressure_qc??'—'],['Temperature QC',exact?.temperature_qc??'—'],['Source','Ifremer Argo GDAC'],['Retrieved at (UTC)',prettyDate(d.checked_at)]])}</div>
      <p class="lab-footnote">The cards show one actual paired measurement from the newest usable profile (the first available pressure level), not a daily average or a forecast. ${escapeHtml(d.quality_note)} ${d.skipped_newer_profiles?`${d.skipped_newer_profiles} newer catalogue entries were skipped because they did not yield a usable paired profile.`:''}</p>
      <p><a href="${escapeHtml(d.source_url)}" target="_blank" rel="noopener noreferrer">Open source NetCDF profile ↗</a></p>`;
    status.textContent='Latest usable global profile retrieved. Values below are actual paired measurements, not averages.';
  }catch(e){out.innerHTML=`<p class="error-text">${escapeHtml(e.message||'Could not retrieve global observations.')}</p>`;status.textContent='Global refresh was unsuccessful. Please try again.';}
  finally{button.disabled=false;}
}

$('global-latest-refresh').addEventListener('click',runGlobalLatest);
$('chat-form').addEventListener('submit',(e)=>{e.preventDefault();submitQuestion($('question').value);});
$('question').addEventListener('keydown',(e)=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();submitQuestion($('question').value);}});
$('question').addEventListener('input',()=>{$('question').style.height='auto';$('question').style.height=Math.min($('question').scrollHeight,120)+'px';});
$('permanent-source').addEventListener('click',()=>switchSource('permanent').catch(showError));
$('upload-source').addEventListener('click',()=>switchSource('upload').catch(showError));
$('upload-button').addEventListener('click',activatePrepared);
$('remove-upload').addEventListener('click',async()=>{if(state.busy)return;setBusy(true);try{await api('/api/upload',{method:'DELETE'});state.conversations.upload.forEach(disposeWithin);state.conversations.upload=[];state.upload=null;state.pending=null;state.selected=null;$('selected-float').hidden=true;sourceUI();notice('Temporary data removed. The permanent collection is unchanged.');}catch(e){showError(e);}finally{setBusy(false);}});
$('new-chat').addEventListener('click',async()=>{if(state.busy)return;try{await api(`/api/history?source=${state.source}`,{method:'DELETE'});state.conversations[state.source].forEach(disposeWithin);state.conversations[state.source]=[];sourceUI();notice('');window.scrollTo({top:0});}catch(e){showError(e);}});
$('settings-button').addEventListener('click',()=>$('settings-dialog').showModal());
$('anomaly-button').addEventListener('click',()=>{
  $('anomaly-source-label').textContent=`Scan ${sourceName()}. All comparisons stay within this source.`;
  $('anomaly-form-error').textContent='';$('anomaly-dialog').showModal();
});
$('anomaly-method').addEventListener('change',()=>{
  $('anomaly-method-hint').textContent=$('anomaly-method').value==='peers'?
    'Compares profile means within the same float, calendar month, 5° region, 50 dbar band and processing mode. Needs at least 8 matching profiles.':
    'Compares each interior reading with six nearby readings in its own profile. Needs at least 14 readings, with at least 8 testable centers. Useful for a single uploaded profile.';
});
$('anomaly-form').addEventListener('submit',(event)=>{
  event.preventDefault();if(state.busy)return;
  const options={variable:$('anomaly-variable').value,method:$('anomaly-method').value,threshold:Number($('anomaly-threshold').value),
    float_id:$('anomaly-float').value.trim()||null,min_pressure:Number($('anomaly-min-pressure').value),max_pressure:Number($('anomaly-max-pressure').value)};
  if(options.min_pressure>options.max_pressure){$('anomaly-form-error').textContent='Minimum pressure must not exceed maximum pressure.';return;}
  $('anomaly-dialog').close();
  const question=`Check ${options.variable==='temperature_c'?'temperature':'salinity'} ${options.method==='spikes'?'spikes':'anomalies'} · ${options.float_id?'float '+options.float_id:'all floats'} · ${options.min_pressure}–${options.max_pressure} dbar · threshold ${options.threshold}`;
  submitQuestion(question,options);
});
$('settings-form').addEventListener('submit',async(e)=>{e.preventDefault();const button=e.submitter;button.disabled=true;try{const result=await api('/api/settings',{method:'PUT',body:JSON.stringify({api_key:$('api-key').value,model:$('model').value})});Object.assign(state.session,result);$('api-key').value='';updateEngine();$('settings-dialog').close();notice(result.ai_enabled?'Groq is configured. You can now ask your own questions.':'Session key cleared. Example questions remain available.');}catch(error){$('settings-status').textContent=error.message;}finally{button.disabled=false;}});
document.querySelectorAll('.close-dialog').forEach((b)=>b.addEventListener('click',()=>b.closest('dialog').close()));
$('data-button').addEventListener('click',()=>{if(state.catalog)showData();});
$('examples-button').addEventListener('click',()=>{if(state.catalog)showData(true);});
document.addEventListener('keydown',(event)=>{
  if(event.key.toLowerCase()==='n'&&!event.ctrlKey&&!event.metaKey&&!event.altKey&&
      !event.target.closest('input,textarea,[contenteditable],dialog')){
    event.preventDefault();$('new-chat').click();
  }
});
init();

function workspacePayload(extra={}) { return {source:state.source, upload_id:state.source==='upload'?state.upload?.id:null, ...extra}; }
function prettyDate(value){if(!value)return 'Unavailable';const d=new Date(value);return Number.isNaN(d.getTime())?String(value):d.toLocaleString(undefined,{timeZone:'UTC',timeZoneName:'short'});}
function renderKV(items){return `<dl class="lab-kv">${items.map(([k,v])=>`<div><dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v??'—')}</dd></div>`).join('')}</dl>`;}
function labError(id,error){$(id).innerHTML=`<span class="error-text">${escapeHtml(error.message||'Request failed')}</span>`;}
async function runLatest(){const out=$('latest-output');out.textContent='Searching the selected dataset…';try{const data=await api('/api/intelligence/latest',{method:'POST',body:JSON.stringify(workspacePayload())});const o=data.observation;if(!o){out.textContent='No quality-controlled temperature or salinity observation is available in this workspace.';return;}out.innerHTML=`<div class="lab-result-title">Latest available measurement</div><div class="lab-metrics"><div><strong>${o.temperature_c==null?'—':escapeHtml(o.temperature_c+' °C')}</strong><span>Temperature</span></div><div><strong>${o.salinity_psu==null?'—':escapeHtml(o.salinity_psu+' PSU')}</strong><span>Salinity</span></div></div>${renderKV([['Observation time (UTC)',prettyDate(o.profile_time)],['Float ID',o.float_id],['Latitude',o.latitude],['Longitude',o.longitude],['Pressure',o.pressure_dbar==null?'—':o.pressure_dbar+' dbar'],['Profile',o.profile_id]])}<p class="lab-footnote">${escapeHtml(data.note)}</p>`;}catch(e){labError('latest-output',e);}}
async function runLabAnomaly(){const out=$('lab-anomaly-output');out.textContent='Scanning for potential anomalies…';try{const data=await api('/api/anomalies',{method:'POST',body:JSON.stringify(workspacePayload({options:{variable:$('lab-anomaly-variable').value,method:$('lab-anomaly-method').value,threshold:3.5,min_pressure:0,max_pressure:12000}}))});const a=data.anomaly||{};out.innerHTML=`<strong>${escapeHtml(data.answer)}</strong><div class="lab-metrics"><div><strong>${nf.format(a.assessed||0)}</strong><span>Assessed</span></div><div><strong>${nf.format(a.flagged||0)}</strong><span>Flagged for review</span></div></div><p class="lab-footnote">Flags indicate statistical outliers for review, not confirmed ocean events.</p>`;}catch(e){labError('lab-anomaly-output',e);}}
async function runCompare(){const out=$('compare-output');const ids=[...new Set($('compare-ids').value.split(',').map(x=>x.trim()).filter(Boolean))];if(ids.length<2){out.textContent='Enter at least two float IDs separated by commas.';return;}out.textContent='Comparing float observations…';try{const data=await api('/api/intelligence/compare',{method:'POST',body:JSON.stringify(workspacePayload({float_ids:ids}))});if(!data.rows.length){out.textContent='No matching float IDs were found in this workspace.';return;}const cols=[['float_id','Float ID'],['profiles','Profiles'],['mean_temperature_c','Mean temp (°C)'],['min_temperature_c','Min temp'],['max_temperature_c','Max temp'],['mean_salinity_psu','Mean salinity'],['latest_observation','Latest record']];out.innerHTML=`<div class="lab-table-wrap"><table class="lab-table"><thead><tr>${cols.map(c=>`<th>${c[1]}</th>`).join('')}</tr></thead><tbody>${data.rows.map(r=>`<tr>${cols.map(([k])=>`<td>${escapeHtml(k==='latest_observation'?prettyDate(r[k]):r[k]??'—')}</td>`).join('')}</tr>`).join('')}</tbody></table></div><p class="lab-footnote">${escapeHtml(data.note)} Floats without matching records are omitted.</p>`;}catch(e){labError('compare-output',e);}}
async function runDepth(){const note=$('depth-note');const container=$('depth-chart');note.textContent='Loading vertical profile…';try{const data=await api('/api/intelligence/depth',{method:'POST',body:JSON.stringify(workspacePayload({float_id:$('depth-float').value.trim()||null,variable:$('depth-variable').value,max_pressure:3000}))});if(!data.rows.length){note.textContent='No matching pressure-level measurements found.';return;}if(!window.echarts){note.textContent='Chart library unavailable.';return;}const old=echarts.getInstanceByDom(container);if(old)old.dispose();const chart=chartFor(container);const variable=data.variable==='temperature_c'?'Temperature (°C)':'Salinity (PSU)';chart.setOption({tooltip:{trigger:'axis'},grid:{left:60,right:25,top:25,bottom:50},xAxis:{type:'value',name:variable,nameLocation:'middle',nameGap:32},yAxis:{type:'value',inverse:true,name:'Pressure (dbar)',nameLocation:'middle',nameGap:45},series:[{type:'line',smooth:true,symbolSize:6,data:data.rows.map(r=>[r.mean_value,r.pressure_bin_dbar]),lineStyle:{width:3},areaStyle:{opacity:.08}}]});note.textContent=`${data.axis_note} Each point summarizes readings in a 50 dbar pressure bin; ${data.rows.length} bins returned.`;}catch(e){note.textContent=e.message;}}
let latestReportText='';
async function runReport(){const out=$('report-output');out.textContent='Generating scientific summary…';try{const r=await api('/api/intelligence/report',{method:'POST',body:JSON.stringify(workspacePayload())});const latest=r.latest_observation||{};const coverage=r.coverage||{},summary=r.summary||{};const lines=[r.title,`Generated: ${r.generated_at}`,`Workspace: ${r.source}`,`Observations: ${coverage.observations??0}`,`Profiles: ${coverage.profiles??0}`,`Floats: ${coverage.floats??0}`,`Coverage: ${coverage.start_date||'—'} to ${coverage.end_date||'—'}`,`Mean temperature: ${summary.mean_temperature_c??'—'} °C (${summary.temperature_samples??0} samples)`,`Mean salinity: ${summary.mean_salinity_psu??'—'} PSU (${summary.salinity_samples??0} samples)`,`Latest observation: ${latest.profile_time||'Unavailable'}`,`Latest float: ${latest.float_id||'Unavailable'}`,`Latest temperature: ${latest.temperature_c??'—'} °C`,`Latest salinity: ${latest.salinity_psu??'—'} PSU`,'Scientific notes:',...r.limitations.map(x=>`- ${x}`),r.interpretation];latestReportText=lines.join('\n');out.innerHTML=`<h4>${escapeHtml(r.title)}</h4>${renderKV([['Generated',r.generated_at],['Observations',nf.format(coverage.observations||0)],['Profiles',nf.format(coverage.profiles||0)],['Floats',nf.format(coverage.floats||0)],['Date coverage',`${coverage.start_date||'—'} → ${coverage.end_date||'—'}`],['Mean temperature',`${summary.mean_temperature_c??'—'} °C`],['Mean salinity',`${summary.mean_salinity_psu??'—'} PSU`],['Latest observation',latest.profile_time||'Unavailable'],['Latest float',latest.float_id||'Unavailable']])}<strong>Scientific limitations</strong><ul>${r.limitations.map(x=>`<li>${escapeHtml(x)}</li>`).join('')}</ul><button class="lab-download" id="download-report">Download report (.txt)</button>`;$('download-report').addEventListener('click',()=>{const blob=new Blob([latestReportText],{type:'text/plain;charset=utf-8'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='FloatChat_Ocean_Report.txt';a.click();URL.revokeObjectURL(url);});}catch(e){labError('report-output',e);}}
$('latest-run').addEventListener('click',runLatest);
$('lab-anomaly-run').addEventListener('click',runLabAnomaly);
$('compare-run').addEventListener('click',runCompare);
$('depth-run').addEventListener('click',runDepth);
$('report-run').addEventListener('click',runReport);
