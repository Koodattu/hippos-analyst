
const el = id => document.getElementById(id);
const data = JSON.parse(el('data').textContent);
const {test:r, archive, research, coverage, weather, estimates} = data;
const num = (n, decimals=0) => Number.isFinite(n)
  ? n.toLocaleString('fi-FI', {minimumFractionDigits:decimals, maximumFractionDigits:decimals, useGrouping:true})
  : '–';
const pct = (n, decimals=2) => Number.isFinite(n) ? num(n*100,decimals)+' %' : '–';
const signed = (n, d=0) => {
  const sign=Math.abs(n)<.5*10**(-d)?'':n>0?'+':'−';
  return sign+num(Math.abs(n),d);
};
const humanDate = date => date.split('-').reverse().map(Number).join('.');
const hits = n => num(n,Number.isInteger(n)?0:2);
const dateSpan = `${humanDate(r.start)}–${humanDate(r.end)}`;
const delta = n => `<span class="${n>0?'pos':n<0?'neg':''}">${signed(n)}</span>`;
const text = (id,html) => { el(id).innerHTML = html; };
const note = words => `<p class="small">${words}</p>`;
const summary = words => `<div class="summary">${words}</div>`;
const metrics = items => `<dl class="stats">${items.map(([label,value]) =>
  `<div><dt>${label}</dt><dd>${value}</dd></div>`).join('')}</dl>`;
const body = (labels,rows,cls='') => `<table class="${cls}"><thead><tr>${labels.map(v =>
  `<th scope="col">${v}</th>`).join('')}</tr></thead><tbody>${rows.map(([k,...rest]) =>
  `<tr><th scope="row">${k}</th>${rest.map(v=>`<td>${v}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
const choose = (id,render) => {
  const update = () => render(el(id).value);
  el(id).addEventListener('change',update);
  update();
};
const names = {model:'Uusi malli',market:'Peli­suosikki',current:'Nykyinen malli',prior:'Koemalli',leader:'Neuro­verkko',expanded:'Cat­Boost'};
const palette = {model:'var(--model)',current:'var(--current)',market:'var(--market)',prior:'var(--model)',leader:'#4858a8',expanded:'#9f4b24'};
const interval = stat => `${signed(stat.interval[0]*100,2)} … ${signed(stat.interval[1]*100,2)}`;
const series = ['model','market','current'];

function bars(rows, units='percentage') {
  const high = Math.max(...rows.map(x=>Math.abs(x[1])));
  const top = units==='percentage' ? [.05,.1,.15,.2,.3,.5,.75,1].find(x=>x>=high) : Math.ceil(high*2)/2;
  const tick = i => units==='percentage'?pct(i,Number.isInteger(100*i)?0:1):num(i,1);
  return `<div class="meters">${rows.map(([key,value,label]) =>
    `<div class="bar-row ${key==='model'?'dominant':''}">
      <span class="bar-label">${label??names[key]}</span>
      <span class="track" aria-hidden="true"><span class="fill" style="--bar:${palette[key]??'var(--model)'};width:${100*Math.abs(value)/top}%"></span></span>
      <span class="bar-val">${units==='percentage'?pct(value):signed(value,2)+' s'}</span>
    </div>`).join('')}<div class="axis" aria-hidden="true"><span>0</span><span>${tick(top/2)}</span><span>${tick(top)}</span></div></div>`;
}

const prompts = {
  win:'Ykkösvalinta voitti lähdön.',
  pick_places:'Ykkösvalinta sijoittui ensimmäiseksi, toiseksi tai kolmanneksi.',
  winner_covered:'Voittaja oli ennusteen kolmen kärjessä.',
  set:'Kolme parasta hevosta löytyi missä tahansa järjestyksessä.',
  order:'Ensimmäinen, toinen ja kolmas sija osuivat kaikki oikein.'
};
el('dates').textContent = `Historiallinen testi  ·  ${dateSpan}`;
choose('metric',key=>{
  const n = key==='win'?r.matched:r.both;
  const score = name => key==='win'?r.paired[name].win.hit:r.paired[name].podium[key];
  const ci = key==='win'?r.deltas.model_market_paired.hit:r.podium_deltas.market[key];
  const diff = (score('model')-score('market'))*100;
  const sign = ci.interval[0]<=0 && ci.interval[1]>=0 ? ' Ero voi johtua sattumasta.' : '';
  text('race',`<p>${prompts[key]} Vertailussa on ${num(n)} lähtöä, joissa kaikilla startanneilla oli voittajakerroin.</p>`+
    bars(series.map(k=>[k,score(k)]))+
    summary(`<strong>${signed(diff,2)} prosenttiyksikköä</strong> pelisuosikkiin verrattuna. 95 %:n luottamusväli on ${interval(ci)} prosenttiyksikköä.${sign}`)+
    note('Tasakertoimilla osuma jaetaan suosikkien kesken. Luottamusväli perustuu kokonaisten kilpailupäivien uudelleenotantaan.'));
});

const comparePicks = r.errors.model.subsets.disagree;
const clash = r.errors.model.cases;
const segments = [
  ['Uusi malli osui',clash.model_only.n,palette.model],
  ['Peli­suosikki voitti',clash.market_only.n,palette.market],
  ['Molemmat erehtyivät',comparePicks.n-clash.model_only.n-clash.market_only.n,palette.current]
];
text('disagree',`<div class="record"><strong>${num(comparePicks.n)}</strong><span>lähtöä</span></div>
  <p>Eri ykkösvalinnat kattoivat ${pct(comparePicks.n/r.errors.model.valid,1)} vertailukelpoisista lähdöistä.</p>
  <div class="split" aria-hidden="true">${segments.map(([,n,col])=>`<span style="--color:${col};--w:${n*100/comparePicks.n}%"></span>`).join('')}</div>
  ${segments.map(([label,n,c])=>`<div class="share"><span><span class="key" style="--bar:${c}"></span>${label}</span>
    <strong>${num(n)}</strong><span class="percent">${pct(n/comparePicks.n,1)}</span></div>`).join('')}`+
  note(`Kun molemmat valitsivat saman hevosen, se voitti ${pct(r.errors.model.subsets.agree.model,1)} lähdöistä. Tasasuosikit on rajattu pois.`));
text('all',`<h3>Kaikki testijakson lähdöt</h3>`+metrics([
  ['Lähtöjä',num(r.n)],['Uusi malli',pct(r.all.model.win.hit)],['Nykyinen malli',pct(r.all.current.win.hit)],
  ['Osumien muutos',signed(r.all.model.win.hits-r.all.current.win.hits, Number.isInteger(r.all.current.win.hits)?0:1)]])+
  note(`Mukana on ${num(r.n-r.matched)} lähtöä, joista puuttuu vähintään yksi voittajakerroin. Molemmat mallit opetettiin uudelleen ennen testijaksoa. Ero nykyiseen malliin on ${signed(100*r.deltas.model_current_all.hit.mean,2)} prosenttiyksikköä (95 %:n luottamusväli ${interval(r.deltas.model_current_all.hit)}).`));

if(data.stability){
  const y=data.stability.corrected.model;
  el('all').insertAdjacentHTML('beforeend',note(`Yksi neuroverkko löysi ${hits(r.all.leader.win.hits)} voittajaa. Uusi yhdistelmä löysi aluksi ${hits(y.before.hits)} ja pyöristysvirheen korjauksen jälkeen ${hits(y.after.hits)}. <a href="#toistot">Miten tulos vaihteli eri kokeissa?</a>`));
}
if(r.card_check?.current && r.card_check.market){
  const card=r.card_check.current, price=r.card_check.market;
  el('all').insertAdjacentHTML('beforeend',`<details><summary>Kun kokoonpano oli tiedossa jo ennen lähtöä</summary>
    <p>Ennen lähtöä tallennettu kokoonpano täsmäsi lopputuloksiin ${num(card.n)} lähdössä ${num(card.delta.hit.days)} kilpailupäivänä. Uusi malli löysi ${hits(card.model.hits)} voittajaa ja nykyinen ${hits(card.benchmark.hits)}. Eron 95 %:n luottamusväli on ${interval(card.delta.hit)} prosenttiyksikköä.</p>
    <p>Kaikki kertoimet löytyivät ${num(price.n)} lähdöstä. Näissä uusi malli osui ${hits(price.model.hits)} ja pelisuosikki voitti ${hits(price.benchmark.hits)} kertaa. Ennusteet laskettiin jälkikäteen. Näin pieni otos ei vielä kerro, kumpi malli toimii paremmin tulevissa lähdöissä.</p></details>`);
}
if(data.timing){
  const {times,evidence}=data.timing;
  const {matched,strict,filtered}=evidence;
  const stats=times.toto;
  const groups=[['Sama kokoonpano',matched],['Aikaraja täyttyy',strict],['Ei tiedossa myöhäisiä tulosversioita',filtered]];
  el('all').insertAdjacentHTML('beforeend',`<details><summary>Olivatko kaikki tiedot saatavilla viisi minuuttia ennen lähtöä?</summary>
    <p>Testijakson ${num(stats.total)} Toto-lähdöstä ${num(stats.n)}:lle löytyi sekä aikataulu että siihen verrattavissa oleva lähtöaika. Lähtö viivästyi vähintään viisi minuuttia ${num(stats.late5)} kertaa (${pct(stats.late5/stats.n,1)}). ${num(stats.early5)} lähtöä alkoi vähintään viisi minuuttia etuajassa.</p>
    <p>Osallistujaluettelo oli tallennettu tyypillisesti ${num(matched.runner_age.median)} minuuttia ennen aikataulun mukaista lähtöä. Sekä aikataulun että toteutuneen ajan mukaan ravipäivän, lähdön ja osallistujien tiedot olivat tallessa vähintään viisi minuuttia ennen lähtöä ${num(strict.n)} tapauksessa.</p>
    <p>Näistä ${num(strict.history.fields_with_late)} lähdössä hevosen aiemmasta startista oli käytössä tulosversio, joka tallennettiin vasta aikarajan jälkeen. Varhaisempi versio on saattanut olla käytettävissä. Monesta vanhasta tuloksesta tallennusaika puuttuu.</p>`+
    body(['Rajaus','Lähtöjä','Uusi malli','Neuro­verkko','Nykyinen malli'],groups.filter(([,g])=>g.n).map(([k,g])=>
      [k,num(g.n),hits(g.all.model.hits),hits(g.all.leader.hits),hits(g.all.current.hits)]))+
    note('Kolme viimeistä saraketta näyttävät oikeiden voittajien määrät. Neuroverkko on kuusi rinnakkaista arviota tekevä malli. Viimeisessä rajauksessa tarkistettiin kunkin hevosen enintään 12 edellistä starttia. Rajaus ei takaa, että kaikki tiedot olivat käytössä jo silloin.')+'</details>');
}
const placeLabels = [
  ['pick_places','Ykkösvalinta kolmen joukossa'],['winner_covered','Voittaja kolmessa valinnassa'],
  ['set','Oikea kolmikko'],['order','Tarkka järjestys'],['overlap','Oikeita hevosia keskimäärin']
];
text('trios',body(['Osuma',...series.map(k=>names[k])],placeLabels.map(([key,label])=>
  [label,...series.map(k=>key==='overlap'?num(r.paired[k].podium[key],2):pct(r.paired[k].podium[key]))]),'metric-table')+
  note(`Mukana on ${num(r.both)} lähtöä, joissa kolme ensimmäistä sijaa ovat yksiselitteisiä. Pelaajien järjestys perustuu voittajakertoimiin.`));
text('inclusion',`<div class="record"><strong>${pct(r.place.neural.ranking.set)}</strong><span>kolmikot oikein</span></div>
  <p>Kun valitaan kolme todennäköisimmin kolmen joukkoon sijoittuvaa hevosta, saadaan keskimäärin <strong>${num(r.place.neural.ranking.overlap,2)} oikeaa</strong> hevosta.</p>`+
  summary(`Muutos voittotodennäköisyyden mukaiseen kolmikkoon on ${signed(100*r.place_gain.set.mean,2)} prosenttiyksikköä.`)+
  `<details><summary>Miten sijoitus arvioidaan?</summary><p>Malli arvioi ensin voittajan, sitten toisen sijan jäljelle jäävistä ja lopuksi kolmannen sijan. Kaikki mahdolliset järjestykset lasketaan mukaan. Hevosten sijoitustodennäköisyyksien summa on kolme.</p>
  <p>Kun valitaan todennäköisin tarkka järjestys, osuvuus on ${pct(r.place.neural.joint.order)}.</p></details>`);

if(r.place_market){
  el('inclusion').insertAdjacentHTML('beforeend',note(`Ero pelisuosikkien kolmikkoon on ${signed(r.place_market.set.mean*100,2)} prosenttiyksikköä. Luottamusväli ${interval(r.place_market.set)} sisältää nollan.`));
}
choose('compared',key=>{
  const e = r.errors[key],m = e.missed.model;
  const cases = [['both','Molemmat osuivat'],['model_only','Vain malli osui'],['market_only','Vain pelisuosikki voitti'],['neither','Molemmat erehtyivät']];
  text('decisions',body(['Tulos','Lähtöjä','Osuus','Mallin valinta laukkasi'],cases.map(([k,label])=>{
    const v=e.cases[k];
    return [label,num(v.n),pct(v.n/e.valid,1),pct(v.model.gallop/v.n,1)];
  }))+`<p>Kun mallin ykkösvalinta hävisi, se laukkasi <strong>${pct(m.gallop/m.n,1)}</strong> ja tuli hylätyksi <strong>${pct(m.dq/m.n,1)}</strong> tapauksista. Osuudet menevät päällekkäin.</p>`+
  note(`Vertailussa on ${num(e.valid)} lähtöä. Tasasuosikin takia sivuun jäi ${num(e.tied)} lähtöä. Laukka ei aina johda hylkäykseen.`)+
  `<details><summary>Miten vahvoille suosikeille kävi?</summary>
    <p>Malli antoi ykkösvalinnalleen vähintään 50 %:n voittomahdollisuuden ${num(m.backed)} lähdössä. Näistä se hävisi ${num(m.backed_lost)} ja laukkasi häviöön päättyneissä lähdöissä ${num(m.backed_broke)} kertaa.</p>
    <p>Voittaja sai mallilta alle 5 %:n mahdollisuuden ${num(m.outsider)} lähdössä, joissa mallin ykkösvalinta hävisi.</p></details>`);
  if(e.subsets.market_gap_0){
    const labels=[[0,'Alle 2'],[2,'2–5'],[5,'5–10'],[10,'10–20'],[20,'Vähintään 20']];
    const gaps = source => body(['Ero, %-yks.','Lähtöjä','Malli osui','Peli­suosikki voitti'],labels.flatMap(([edge,label])=>{
      const g=e.subsets[source+'_gap_'+edge];
      return g?[[label,num(g.n),pct(g.model,1),pct(g.market,1)]]:[];
    }));
    el('decisions').insertAdjacentHTML('beforeend',`<details><summary>Kuinka selvästi malli ja pelaajat olivat eri mieltä?</summary>
       <p>Kun ykkösvalinnat poikkesivat, vertasimme näille kahdelle hevoselle annettuja voittomahdollisuuksia. Esimerkiksi 30 % ja 27 % eroavat kolmella prosenttiyksiköllä.</p>
       <h4>Pelisuosikin etumatka kertoimien mukaan</h4>${gaps('market')}
       <h4>Mallin suosikin etumatka mallin mukaan</h4>${gaps('model')}
       ${note('Taulukoissa ovat samat lähdöt eri tavoin ryhmiteltyinä. Jos kumpikaan suosikki ei voittanut, voittaja oli jokin muu hevonen.')}</details>`);
  }
});
const legend = '<div class="legend"><span><i class="ring"></i>Arvio</span><span><i class="vertical"></i>Toteuma</span></div>';
function reliability(rows,small=false){
  return `<table><thead><tr><th scope="col">${small?'Ryhmä':'Arvioitu voiton mahdollisuus'}</th><th scope="col" class="points">0–100 %</th>
    <th scope="col">Arvio</th><th scope="col">Toteuma</th><th scope="col">${small?'Startteja':'Lähtöjä'}</th></tr></thead>
    <tbody>${rows.map(([name,p,t,n])=>`<tr><th scope="row">${name}</th>
      <td class="points" aria-hidden="true"><div class="pair"><i style="left:${100*p}%"></i><b style="left:${100*t}%"></b></div></td>
      <td>${pct(p,1)}</td><td class="pos">${pct(t,1)}</td><td>${num(n)}</td></tr>`).join('')}</tbody></table>`;
}
choose('hazard',key=>{
  const m=r.incidents[key].combined;
  text('risk',note('Hevoset on jaettu arvioidun riskin mukaan viiteen yhtä suureen ryhmään.')+
    legend+reliability(m.groups.map((g,i)=>[['Pienin','2.','3.','4.','Suurin'][i],g.predicted,g.observed,g.n]),true)+
    note(`Testijakson ${num(m.n)} startista ${num(m.positive)} ${key==='gallop'?'sisälsi laukan':'päättyi hylkäykseen'}. Sama hevonen voi olla mukana useassa lähdössä.`)+
    `<details><summary>Kuinka usein keulahevonen löytyi?</summary><p>Ensimmäisen väliajan kohdalla mainittu hevonen oli mallin keulasuosikki ${pct(r.incidents.lead.hit,1)} lähdöistä. Vertailuun löytyi ${num(r.incidents.lead.n)} lähtöä. Ensimmäisen väliajan kohdalla mainittu hevonen voitti ${pct(r.incidents.lead.win,1)} lähdöistä.</p></details>`);
});
choose('confidence-source',key=>{
  const values = r.paired[key];
  text('confidence',legend+reliability(values.calibration.map(g=>[
    `${num(100*g.lo)}–${num(g.hi*100)} %`,g.confidence,g.hit,g.n]))+
    note(`Ykkösvalinnan keskimääräinen arvio oli ${pct(values.win.confidence)} ja osuvuus ${pct(values.win.hit)}. Kertoimista lasketut voittomahdollisuudet on suhteutettu sataan prosenttiin.`));
});

names.residual = 'Malli ja kertoimet';
palette.residual = '#a34518';
let seasons;
const total = archive.aggregate;
const historic = archive.aggregate.paired.model?'model':'prior';
const views = {paired:[historic,'market','current'],all:['leader','expanded'],closing:['residual','market','model']};
let methods = views.paired;
const annual = year => {
  const view=el('history-view').value;
  const scores=view==='closing'?archive.closing.years[year].scores:archive.years[year][view];
  return methods.map(k=>scores[k]?.hit);
};
if(!archive.families) el('history-view').querySelector('[value=all]').remove();
if(!archive.closing) el('history-view').querySelector('[value=closing]').remove();
el('history-view').hidden=el('history-view').options.length===1;
function trend(year){
  const values = seasons.flatMap(annual).filter(Number.isFinite);
  const low = Math.floor(Math.min(...values)*10)*10;
  const high = Math.ceil(Math.max(...values)*10)*10;
  const width = Math.max(el('timeline').clientWidth,240);
  const x = i=>42+(width-60)*i/(seasons.length-1);
  const y = v=>174-155*(v*100-low)/(high-low);
  let lines = '';
  for(let i=low;i<=high;i+=5){
    const row = y(i/100);
    lines += `<path d="M37,${row}H${width-5}" stroke="var(--rule)"/><text x="0" y="${row+4}">${i} %</text>`;
  }
  const selected = x(seasons.indexOf(year));
  lines += `<path d="M${selected},12V177" stroke="var(--ink)" stroke-opacity=".55" stroke-dasharray="3 4"/>`;
  const step = width<340?6:width<450?4:3;
  seasons.forEach((s,i)=>{
    const remaining = seasons.length-i-1;
    if((i%step===0 && remaining>step/2)||remaining===0) {
      lines += `<text x="${x(i)}" y="195" text-anchor="middle">${s}</text>`;
    }
  });
  const strokes = ['','7 4','2 3'];
  const labels = methods.map((key,i)=>`<span><svg width="22" height="6" aria-hidden="true" style="width:22px;margin:0"><path d="M0,3H22" stroke="${palette[key]}" stroke-dasharray="${strokes[i]||'none'}" stroke-width="3"/></svg>${names[key]}</span>`);
  for(let m=methods.length-1;m>=0;m--){
    let pen=false,path='',dots='';
    const ink=palette[methods[m]];
    seasons.forEach((s,i)=>{
      const v=annual(s)[m];
      if(!Number.isFinite(v)){pen=false;return;}
      path+=`${pen?'L':'M'}${x(i)},${y(v)}`;
      pen=true;
      if(s===year) dots+=`<circle cx="${x(i)}" cy="${y(v)}" r="4.2" fill="${ink}"/>`;
    });
    lines += `<path d="${path}" fill="none" stroke="${ink}" stroke-width="${m===0?2.8:2.2}" stroke-linejoin="round" stroke-dasharray="${strokes[m]||'none'}"/>${dots}`;
  }
  return `<div class="legend">${labels.join('')}</div>
    <svg role="img" aria-label="Osumat vuosittain. Tarkat arvot ovat taulukossa." viewBox="0 0 ${width} 204">${lines}</svg>`;
}
function countYear(year){
  const view=el('history-view').value;
  if(view==='closing') return num(archive.closing.years[year].n);
  return num(view==='paired'?archive.years[year].matched:archive.years[year].n);
}
function drawYear(year){
  text('timeline',trend(year));
  const rates=annual(year);
  const results=rates.map((v,i)=>[names[methods[i]],pct(v,1)]);
  const both=el('history-view').value==='all';
  if(both) results.push(['Ero osumissa',signed(Math.round((rates[0]-rates[1])*archive.years[year].n))]);
  text('year-stats',metrics(results)+
    note(`${year} · ${countYear(year)} lähtöä${both?'':', joissa kaikilla oli kerroin'}.`));
}
choose('history-view',view=>{
  methods = views[view];
  const selected=el('year').value;
  seasons=Object.keys(view==='closing'?archive.closing.years:archive.years);
  el('year').innerHTML=seasons.map(y=>`<option value="${y}">${y}</option>`).join('');
  el('year').value=seasons.includes(selected)?selected:seasons.at(-1);
  text('history-note',view==='closing'?note('Jälkivertailu käyttää lopullisia kertoimia. Ne eivät olleet tiedossa ennustetta tehtäessä.'):'');
  drawYear(el('year').value);
  const rows = seasons.map(y=>[y,...annual(y).map(v=>pct(v,1)),countYear(y)]).reverse();
  text('years',body(['Vuosi',...methods.map(k=>names[k]),'Lähtöjä'],rows));
  if(view==='closing'){
    const {scores,n,deltas}=archive.closing.all;
    const ahead=seasons.filter(y=>annual(y)[0]>annual(y)[1]).length;
    text('totals',body(['Lopulliset kertoimet','Osumat','Osuvuus'],methods.map(k=>
      [names[k],hits(Math.round(scores[k].hit*n*100)/100),pct(scores[k].hit)]))+
      summary(`Malli ja kertoimet yhdessä voittivat pelisuosikin ${ahead===seasons.length?'kaikkina '+num(ahead)+' vertailuvuonna':num(ahead)+' vuonna '+num(seasons.length)+':sta'}. Ero oli ${signed(100*deltas.residual.hit.mean,2)} prosenttiyksikköä (95 %:n luottamusväli ${interval(deltas.residual.hit)}).`)+
      note(`Vertailussa on ${num(n)} lähtöä. Yhdistelmän painot perustuvat aiempien vuosien ennusteisiin. Ensimmäiset kaksi vuotta jäivät siksi pois.`));
    return;
  }
  text('totals',body(['Koko arkistotesti','Kaikki lähdöt','Kertoimet tiedossa'],
       methods.map(k=>[names[k],pct(total.all[k]?.hit),pct(total.paired[k].hit)]))+
    note(`Yhteensä ${num(total.n)} lähtöä, joista ${num(total.matched)} mukana kerroinvertailussa.`)+
    (view==='all'?note('Vertailussa ovat kuuden arvion neuroverkko ja syvempi CatBoost. Ero osumissa kertoo, montako voittajaa enemmän neuroverkko löysi.'):''));
});
choose('year',drawYear);
window.addEventListener('resize',()=>drawYear(el('year').value));
el('year-stats').parentElement.insertAdjacentHTML('beforeend',note(
  `Arkistotesti ${humanDate(archive.start)}–${humanDate(archive.end)}. Mallit opetettiin uudelleen kahden vuoden välein. Ensimmäiset ${num(archive.warmup)} lähtöä käytettiin vain opetukseen. ${archive.selected?'Sama menetelmä oli käytössä koko jakson. Ensimmäisen jakson alussa yhdistelmän painoille ei vielä ollut vertailutuloksia. Vuosia 2022–2024 käytettiin myös mallin valintaan.':'Arkistotestin malliyhdistelmä poikkeaa uusimmasta testistä.'}`));

const races = {
  breed:{breed_LAMMINVERISET:'Lämmin­veriset',breed_SUOMENHEVOSET:'Suomen­hevoset',breed_KYLMAVERISET:'Kylmä­veriset',breed_A_PONIT:'A-ponit',breed_B_PONIT:'B-ponit'},
  form:{form_RYHMALAHTO:'Ryhmäajo',form_TASOITUSAJO:'Tasoitusajo',form_LINJALAHTO:'Linjalähtö'},
  monte:{monte_False:'Kärrylähtö',monte_True:'Monté'},
  distance:{sprint:'Alle 1 900 m',standard:'1 900–2 300 m',long:'Yli 2 300 m'},
  size:{small:'2–8 hevosta',mid:'9–12 hevosta',large:'Yli 12 hevosta'},
  experience:{at_least_one_new:'Vähintään yksi uusi',established:'Kaikilla kokemusta'},
  evidence:{same_card:'Sama kokoonpano'}
};
choose('group',selected=>{
  const groups = Object.entries(races[selected]);
  const table = (values,models) => body(['Ryhmä',...models.map(k=>names[k])],
    groups.filter(([key])=>values[key]).map(([key,label])=>[
      `${label}<span class="counts">${num(values[key].n)} lähtöä</span>`,...models.map(k=>pct(values[key][k]?.hit,1))
    ]));
  text('breakdown',note(`Kaikki lähdöt · ${dateSpan}`)+table(r.groups,['model','current'])+
    (selected==='experience'?note('Uudella hevosella on alle kolme aiempaa starttia saman ryhmän lähdöissä aineistossa.'):'')+
    (selected==='evidence'?note('Osallistujat ja lähtötiedot vastasivat ennen lähtöä tallennettuja tietoja. Pieni otos painottuu uusimpiin lähtöihin. Ennusteet laskettiin jälkikäteen.'):'')+
    note('Vain lähdöt, joissa jokaisella oli voittajakerroin')+table(r.paired_groups,series)+
    note('Pienissä ryhmissä jo muutama osuma voi muuttaa järjestystä.'));
});

const weatherNames = {heavy:'Raskas rata',cold:'Nolla tai pakkasta',winter:'Talvirata',wet:'Sadetta',soaked:'Sadetta 6 h',thaw:'Nollan ylitys',wind:'Kova tuuli'};
const differences = Object.keys(weatherNames).map(key=>[key,weather.horses[key].time.delta,weatherNames[key]]).sort((a,b)=>b[1]-a[1]);
text('speed',bars(differences,'seconds')+
  note('Ero sekunteina kilometrillä. Plusmerkki tarkoittaa tavallista hitaampaa aikaa. Vertailu koskee saman hevosen laukattomia kärrylähtöjä.')+
  `<details><summary>Miten kelit on rajattu?</summary><p>Kunkin hevosen aikaa verrattiin sen aiempiin vastaaviin aikoihin. Mukana on vähintään kolme starttia kummassakin kelissä. Erot ovat havaittuja yhteyksiä. Niihin voivat vaikuttaa myös muut tekijät.</p>`+
  body(['Olosuhde','Kelin rajaus','Hevosia¹'],differences.map(([k])=>[
    weatherNames[k],({heavy:'Muu rata',cold:'≤ 0 vs. ≥ 10 °C',winter:'Muu rata',wet:'Vähintään 0,2 mm/h',soaked:'Vähintään 1 mm / 6 h',wind:'≥ 20 vs. < 10 km/h',thaw:'Sama puoli nollaa 6 h'})[k],
    num(weather.horses[k].time.n)]))+note('¹ Sama hevonen voi olla mukana eri roturyhmissä. Ponit on rajattu pois.')+'</details>');
const rain = weather.recent.r_all;
text('rain',`<div class="record"><strong>${pct(rain.wet/(rain.wet+rain.false_alarm),1)}</strong><span>sade-ennusteista toteutui</span></div>`+
  body(['Vuorokausi ennen','Satoi','Ei satanut'],[
    ['Sadetta luvassa',num(rain.wet),num(rain.false_alarm)],['Poutaa luvassa',num(rain.miss),num(rain.dry)]])+
  note(`Sateen rajana oli 0,2 mm lähtöajan sisältävällä tunnilla. Vertailussa on ${num(rain.n)} lähtöä vuosilta 2025–2026. Mittausaseman etäisyys radasta oli tyypillisesti ${num(rain.km,1)} km.`)+
  summary('Lähin havaintoasema voi mitata sadetta, vaikka rata olisi kuiva.')+
  (r.weather&&data.check?`<details><summary>Miten yllätyssade vaikutti osumiin?</summary>`+
    body(['Sade','Lähtöjä','Voittaja oikein','Laukka'],[
      ['dry','Poutaa odotetusti'],['miss','Yllätyssade'],['false_alarm','Sadetta ei tullut'],['wet','Satoi odotetusti']
    ].map(([k,label])=>[label,num(r.weather[k].n),pct(r.weather[k].model.hit,1),pct(r.weather[k].gallop,1)]))+
    note('Voittaja oikein tarkoittaa uuden mallin osuvuutta. Laukka kertoo, kuinka monessa prosentissa hevosten starteista oli laukka. Ryhmien erot voivat johtua myös lähtöjen kokoonpanosta.')+'</details>':''));
const change = estimates.change;
const weatherRows = [['expected_matched','Aiemmat sääennusteet'],['equal_history','Aiemmat säähavainnot']];
text('weather-test',body(['Hevosen aiemmat startit','Voittaja oikein','Osuvuus'],weatherRows.map(([key,label])=>
  [label,num(estimates.tests[key].wins),pct(estimates.tests[key].hit)]))+
  summary(`${signed(Math.round(change.mean*estimates.n))} osumaa, kun sääksi otettiin aiemman startin toteutunut keli. Ero ${signed(100*change.mean,2)} prosenttiyksikköä, 95 %:n luottamusväli ${interval(change)}.`)+
  note(`Erillinen koe ${num(estimates.n)} lähdöllä. Ero voi johtua sattumasta. Molemmissa käytettiin samoja aiempia startteja ja tulevan lähdön ennustetta. Lähdön omaa toteutunutta säätä ei annettu mallille.`));

const topics = {
  grade:'Sarjataso ja palkinnot',speed:'Kilometriajat',market:'Aiemmat kertoimet',pace:'Vauhti ja keulapaikka',
  form:'Viimeaikainen kunto',relative:'Vertailu vastustajiin',qualifying:'Koe- ja opetuslähdöt',
  gear:'Aiempi varustus',rivals:'Aiemmat vastustajat',venue:'Rata ja olosuhteet',people:'Ohjastaja ja valmentaja',
  pairs:'Yhteiset startit',risk:'Laukat ja hylkäykset',decisions:'Ohjastajan vaihdokset'
};
choose('sort',method=>{
  const groups = research.groups;
  const rows = Object.keys(groups).sort((a,b)=>groups[b][method].dev.hit-groups[a][method].dev.hit);
  text('changes',note(`Muutos oikein ennustettujen voittajien määrässä ${num(research.n)} lähdössä vuosina 2022–2024. Kukin tietoryhmä lisättiin erikseen perusmalliin.`)+
    body(['Lisäys','CatBoost','LightGBM','XGBoost'],rows.map(key=>[topics[key],
      ...['cat','lgb','xgb'].map(k=>delta(Math.round(groups[key][k].dev.hit*research.n)))]))+
    note('Sarakkeet kuvaavat eri malleja. Yksittäisten kokeiden hyötyjä ei voi laskea yhteen.'));
});
const divisions=[
  ['sweep_lamm_9','Lämminveriset'],['sweep_kylma_9','Kylmäveriset ja suomenhevoset'],
  ['sweep_pony_15','Ponit'],['sweep_monte_11','Monté'],['sweep_sulky_9','Kärrylähdöt']
].filter(([key])=>research.specialists?.[key]);
if(divisions.length){
  text('specialists','<h3>Auttaako oma malli eri lähtöryhmille?</h3>'+
    body(['Ryhmä','Lähtöjä','Yhteinen','Oma malli'],divisions.map(([k,label])=>{
      const v=research.specialists[k];
      return [label,num(v.pooled.n),pct(v.pooled.hit,1),pct(v.specialist.hit,1)];
    }))+note('Vuoden 2024 lähdöissä verrattiin kaikkien ryhmien yhteistä neuroverkkoa kullekin ryhmälle erikseen opetettuun verkkoon. Hevonen voi kuulua sekä rotu- että ajotaparyhmään.')+
    note('Eri kokeissa tulokset vaihtelivat. Päävertailun malli käyttää yhteisiä painoja mutta pitää eri rotujen ja ajotapojen aiemmat näytöt erillään.'));
}
const priceArms = [['bare','Ilman kerrointietoa'],['prior','Aiempien starttien kertoimet'],['mentor','Lisäksi opetus kertoimilla']].filter(([k])=>r.paired[k]);
text('teaching',body(['Tieto','Osumat','Osuvuus'],priceArms.map(([k,label])=>{
  const v=r.paired[k].win;
  return [label,hits(v.hits),pct(v.hit)];
}))+note(`Erillinen koe ${num(r.matched)} lähdössä. Viimeisessä kokeessa neuroverkko harjoitteli myös arvioimaan pelaajien valintoja aiemmissa lähdöissä.`));
text('post',body(['Laskutapa','Osuvuus'],[['model','Uusi malli'],['market','Peli­suosikki'],['blend','Malli ja kerroin'],['residual','Yhdistelmä korjattuna']].map(([key,label])=>
  [label,pct(r.paired[key].win.hit)]))+
  note('Jälkikäteen tehty vertailu. Lopullinen kerroin ei ole tiedossa ennustehetkellä. Korjauksessa poistetaan osa mallille ja pelaajille yhteisestä tiedosta.'));
if(r.deltas.residual_market_paired){
  const contrast=r.deltas.residual_market_paired.hit;
  el('post').insertAdjacentHTML('beforeend',summary(`Korjattu yhdistelmä löysi ${hits(r.paired.residual.win.hits)} voittajaa. Ero pelisuosikkiin oli ${signed(contrast.mean*100,2)} prosenttiyksikköä (95 %:n luottamusväli ${interval(contrast)}).`)+
    note('Vielä ei tiedetä, saadaanko sama hyöty 60, 30, 15 tai 5 minuuttia ennen lähtöä kirjatuista kertoimista.'));
}
if(archive.closing){
  const post=archive.closing;
  el('post').insertAdjacentHTML('beforeend','<details><summary>Miten yhdistelmä toimi aiempina vuosina?</summary>'+
    body(['Vuodet','Lähtöjä','Peli­suosikki','Korjattu'],[['early','2011–21'],['development','2022–24'],['test','2025–26']].map(([key,title])=>{
      const s=post[key];
      return [title,num(s.n),pct(s.scores.market.hit,1),pct(s.scores.residual.hit,1)];
    }))+
    note('Painot laskettiin aina aiempien jaksojen ennusteista. Ensimmäinen jakso jäi pois, koska vanhempia ennusteita ei vielä ollut. Yhdistelmä näkee tässä aina lähdön lopulliset kertoimet.')+
    '<a id="open-closing" href="#aika">Katso kerroinvertailu vuosittain</a></details>');
  el('open-closing').addEventListener('click',()=>{
    el('history-view').value='closing';
    el('history-view').dispatchEvent(new Event('change'));
    el('history-view').focus({preventScroll:true});
  });
  if(post.all.scores.six_residual){
    const arms=[
      ['market','Pelisuosikki'],['cat_blend','Syvempi CatBoost'],
      ['six_blend','Kuuden arvion verkko'],['six_residual','Sama verkko, korjattu'],
      ['blend','Uusi malli'],['residual','Uusi malli, korjattu']
    ];
    el('post').insertAdjacentHTML('beforeend','<details><summary>Riittäisikö yksi verkko kertoimien rinnalle?</summary>'+
      body(['Kertoimien tukena','2011–26','2025–26'],arms.map(([k,label])=>
        [label,pct(post.all.scores[k].hit),pct(post.test.scores[k].hit)]))+
      note(`Ensimmäisessä sarakkeessa on ${num(post.all.n)} lähtöä. Viimeiset ${num(post.test.n)} lähtöä näkyvät myös erikseen. Korjauksessa hyödynnettiin verkon arviota siitä, miten pelaajat jakaisivat panoksensa.`)+'</details>');
  }
  if(post.all.switches){
    const {switches,choices}=post.all;
    const groups=[['close','Alle 2'],['narrow','2–&lt;5'],['medium','5–&lt;10'],['wide','Vähintään 10']];
    el('post').insertAdjacentHTML('beforeend','<details><summary>Milloin suosikin vaihtaminen auttoi?</summary>'+
      `<p>Vuosina 2011–2026 korjattu yhdistelmä valitsi muun hevosen kuin pelisuosikin ${num(choices.valid-choices.agree)} lähdössä. Näistä yhdistelmän valinta voitti ${num(choices.first)} kertaa ja pelisuosikki ${num(choices.second)} kertaa.</p>`+
      body(['Ero','Lähtöjä','Peli­suosikki','Yhdistelmä'],groups.map(([k,label])=>{
        const x=switches[k];
        return [label,num(x.n),num(x.favourite),num(x.alternative)];
      }))+note('Ero kertoo, kuinka monta prosenttiyksikköä pelisuosikki oli kertoimien mukaan edellä yhdistelmän valintaa. Viimeiset sarakkeet näyttävät voitot. Tasatilanteet puuttuvat vertailusta.')+'</details>');
  }
}
const profile = data.profile;
text('pedigree',`<p>Kaikista hevosista tunnettiin ikä ja molemmat vanhemmat vain ${num(profile.n)} testilähdössä.</p>`+
  body(['Tieto','Voittaja oikein'],[['baseline','Vertailumalli'],['age','Ikä'],['offspring','Muut jälkeläiset'],['potential','Ikä ja sukutiedot']].map(([k,label])=>
    [label,num(Math.round(profile.n*(k==='baseline'?profile.baseline:profile.tests[k]).hit))]))+
  note('Sukutiedot painottuvat nykyisin kilpaileviin hevosiin. Niitä ei käytetty päävertailussa.'));
const probes = data.probes;
const pairs = {hd:'Hevonen ja ohjastaja',ht:'Hevonen ja valmentaja',dt:'Ohjastaja ja valmentaja'};
const windows = {life:'kaikki startit',last12:'12 starttia',30:'30 vrk',90:'90 vrk',365:'365 vrk',median:'mediaani'};
const factors = [...Object.entries({driver:'Ohjastaja',trainer:'Valmentaja'}).flatMap(([k,name])=>
  Object.entries(windows).map(([time,label])=>[k+'_'+time,`${name}, ${label}`])),
  ...Object.entries(pairs).flatMap(([k,name])=>[[k+'_life',name],[k+'_last10',`${name}, 10 starttia`]]),
  ['horse_short','Hevonen, lyhyt jakso'],['horse_medium','Hevonen, keskipitkä jakso'],['horse_long','Hevonen, pitkä jakso'],
  ['gait_horse','Hevosen laukkariski'],['gait_driver','Ohjastajan laukkariski'],['gait_trainer','Valmentajan laukkariski'],
  ['feedback','Aiemmat ennustevirheet'],['absences','Aiemmat poisjäännit'],['simulation','Lähdön simulointi']];
text('probes',note(`Lisäosumat ${num(research.validation)} lähdössä vuonna 2024. Kunkin lisätiedon paino arvioitiin vuosien 2022–2023 ennusteista. Vertailussa on erillinen neuroverkko.`)+
  body(['Korjauksessa käytetty tieto','Nykyinen malli','Neuroverkko'],factors.map(([key,label])=>
    [label,...[probes.current,probes.network].map(z=>delta(Math.round((z[key]-z.unadjusted)*research.validation)))])));
const modelRows = [
  ['current','Nykyinen CatBoost'],['plain','Neuroverkko, samat perustiedot'],
  ['matched','CatBoost, laajat tiedot'],['expanded','CatBoost, enemmän ja syvempiä puita'],
  ['wide','Neuroverkko, samat laajat tiedot'],
  ['sport','Verkko ja 12 viime starttia'],['features','Verkko ja lisätehtävät'],
  ['single','Verkko, 12 starttia ja lisätehtävät'],['leader','Verkko, kuusi rinnakkaista arviota'],
  ['research','Pieni verkko, 364 tietoa'],['portable','Kevyt verkko, 442 tietoa'],
  ['tree','LightGBM'],['net','Yhdistelmän neuroverkot'],
  ['model','Uusi yhdistelmä']
].filter(([key])=>r.all[key]);
text('models',body(['Malli','Kaikki lähdöt','Kertoimet tiedossa'],modelRows.map(([key,label])=>
  [label,pct(r.all[key].win.hit),pct(r.paired[key].win.hit)]))+
  note(`Voittaja oikein kaikissa ${num(r.n)} testilähdössä ja erikseen ${num(r.matched)} lähdössä, joissa kaikille hevosille oli voittajakerroin. Lähtöjen omat kertoimet eivät olleet mallien käytössä.`)+
  `<details><summary>Mitä verrattiin samoilla tiedoilla?</summary>
   <p>Perustietoihin kuului 44 lukua hevosta kohti. Laajassa vertailussa oli 1 133 lukua. Kummassakin vertailussa päätöspuut ja neuroverkko saivat samat tiedot ja opettelivat ennustamaan voittajaa.</p>
   <p>Muita opetustehtäviä olivat muun muassa sijoitukset, laukat, hylkäykset ja pelaajien suosikkien arviointi. Kaikissa tehtävissä harjoiteltiin vain jo päättyneillä lähdöillä.</p></details>`);
if(r.head_to_head){
  const pair=r.head_to_head;
  const rows=[pair.development,pair.test];
  const lead=pair.test;
  text('pair-test','<h3>Kuuden arvion verkko ja syvempi CatBoost</h3>'+
    body(['Voittaja oikein','2022–2024','2025–2026'],[
      ['Neuroverkko',...rows.map(v=>hits(v.net.hits))],['CatBoost',...rows.map(v=>hits(v.cat.hits))],
      ['Ero',...rows.map(v=>signed(v.net.hits-v.cat.hits))],
      ['Molemmat',...rows.map(v=>num(v.both))],['Vain neuroverkko',...rows.map(v=>num(v.first))],
      ['Vain CatBoost',...rows.map(v=>num(v.second))],['Ei kumpikaan',...rows.map(v=>num(v.neither))],
      ['Eri valinnat',...rows.map(v=>num(v.valid-v.agree))],['Lähtöjä yhteensä',...rows.map(v=>num(v.net.n))]
    ])+
    note(`Ensimmäinen jakso oli kehitystä, toinen testausta varten. Testissä neuroverkko osui ${pct(lead.net.hit)} ja CatBoost ${pct(lead.cat.hit)} lähdöistä. Ero oli ${signed(lead.hit.mean*100,2)} prosenttiyksikköä (95 %:n luottamusväli ${interval(lead.hit)}). `+
      (rows.some(v=>v.tied)?'Yhtä vahvat ykkösvalinnat saavat osan pisteestä. Näitä lähtöjä ei lasketa mukaan valintojen vertailuun.':''))+
    `<details><summary>Auttaako CatBoost yhdessä neuroverkon kanssa?</summary>`+
    body(['Yhdistelmä','Osumat','Osuvuus'],[
      ['leader','Neuroverkko'],['leader_cat','Verkko ja CatBoost'],['net','Valitut verkot'],['net_cat','Valitut verkot ja CatBoost'],
      ['net_trees','Valitut verkot, CatBoost ja LightGBM'],['model','Päävertailun yhdistelmä']
    ].map(([k,label])=>[label,hits(r.all[k].win.hits),pct(r.all[k].win.hit)]))+
    note('Mallien painot arvioitiin vuosien 2022–2024 ennusteista. Vertailu kattaa kaikki testilähdöt.')+'</details>');
}
if(archive.families){
  const families=archive.families;
  const span=families.all;
  const years=Object.values(archive.years);
  const leads=years.filter(y=>y.all.leader.hit>y.all.expanded.hit).length;
  el('pair-test').insertAdjacentHTML('beforeend',summary(
    `Neuroverkko löysi arkistotestissä ${hits(span.net.hits-span.cat.hits)} voittajaa enemmän kuin syvempi CatBoost. ${leads===years.length?'Se johti kaikkina '+num(leads)+' vertailuvuonna.':'Se johti '+num(leads)+' vuonna.'}`));
  el('pair-test').insertAdjacentHTML('beforeend',`<details><summary>Neuroverkko ja CatBoost vuodesta 2009</summary>
    <p>Neuroverkko löysi ${hits(span.net.hits)} voittajaa ja CatBoost ${hits(span.cat.hits)}. Ero oli ${signed(span.delta.hit.mean*100,2)} prosenttiyksikköä (95 %:n luottamusväli ${interval(span.delta.hit)}).</p>`+
    body(['Lähdöt','Lukumäärä','Neuro­verkko','Cat­Boost'],[['early','2009–21'],['development','2022–24'],['recent','2025–26'],['all','2009–26'],['paired','Kerroin tiedossa']].map(([key,title])=>{
      const {net,cat}=families[key];
      return [title,num(net.n),pct(net.hit),pct(cat.hit)];
    }))+
    note('Arkistotestissä molemmat opetettiin kahden vuoden välein. Vuosien 2022–2024 kehityskokeessa opetus tehtiin vain jakson alussa.')+'</details>');
  if(span.favourites){
    const f=span.favourites;
    const picked=f.network.network+f.tree.network-f.network.tree-f.tree.tree;
    const choices=span.choices;
    el('pair-test').insertAdjacentHTML('beforeend','<details><summary>Kumpi osui, kun mallit valitsivat eri hevoset?</summary>'+
      `<p>Malleilla oli eri ykkösvalinta ${num(choices.valid-choices.agree)} lähdössä vuosina 2009–2026. Pelisuosikki saatiin selville lopullisista voittajakertoimista vasta ennusteiden jälkeen.</p>`+
      body(['Suosikin valitsi','Lähtöjä','Verkko osui','CatBoost osui'],[
        ['network','Neuroverkko'],['tree','CatBoost'],['other','Ei kumpikaan'],['tie','Useita suosikkeja'],['missing','Kerroin puuttui']
      ].map(([k,label])=>[label,num(f[k].n),num(f[k].network),num(f[k].tree)]))+
      note(`Kun vain toinen malleista valitsi ainoan pelisuosikin, neuroverkon ja CatBoostin osumien ero oli yhteensä ${signed(picked)}. Kun kumpikaan ei valinnut ainoaa pelisuosikkia, suosikki voitti ${num(f.other.favourite)} lähtöä.`)+'</details>');
  }
}
if(data.controls){
  const {changes,seeds,n}=data.controls;
  const groups=[
    ['auxiliary','Kaikki lisätehtävät yhdessä'],['public','Pelaajien kannatus ja suosikki'],
    ['favourite','Pelkkä suosikin arviointi'],['podium','Toinen ja kolmas sija'],
    ['incidents','Laukka ja hylkäys'],['lead','Keulapaikka'],
    ['errors','Aiemmat ennustevirheet'],['people','Ohjastajat, valmentajat ja työparit'],
    ['grade','Sarjataso ja vastustajat']
  ];
  const rows=groups.map(([key,label])=>{
    const {hit}=changes[key].all;
    return [label,delta(Math.round(hit.mean*n)),signed(hit.mean*100,2),interval(hit)];
  });
  el('models').insertAdjacentHTML('beforeend','<details><summary>Mistä kuuden arvion verkko hyötyi?</summary>'+
    `<p>Kokeessa jätettiin yksi tehtävä tai tietoryhmä kerrallaan pois. Molemmat versiot opetettiin ${num(seeds.length)} kertaa eri alkuarvoilla. Plusmerkki tarkoittaa, että tieto auttoi löytämään voittajan.</p>`+
    body(['Mukana','Lisä­osumat','Ero','95 %:n väli'],rows,'effects')+
    note(`Lisäosumat ovat keskiarvoja samoissa ${num(n)} kehityslähdössä vuosina 2022–2024. Ero ja sen luottamusväli ovat prosenttiyksikköjä. Aineistoa poimittiin uudelleen kokonaisina kilpailupäivinä.`)+
    note('Rivit ovat erillisiä kokeita. Muissa tiedoissa voi yhä olla viitteitä samasta asiasta. Esimerkiksi ohjastajan vaihdos näkyy myös hevosen aiemmissa starteissa.')+'</details>');
}
if(data.stability){
  const s=data.stability;
  const y=s.corrected.model;
  const methods=[['cat','Syvempi CatBoost'],['network','Kuuden arvion verkko'],
    ['tree','LightGBM'],['combination','Yhdistelmä']];
  const n=s.net_cat.all.n;
  const contrast=s.net_cat.all.hit;
  const results=methods.map(([key,label])=>[label,...s[key].hits.map(hits)]);
  el('models').insertAdjacentHTML('beforeend',`<h3 id="toistot" tabindex="-1">Toistuiko tulos?</h3>
    <p>Ohjastajan tai valmentajan aiemmista tuloksista laskettuun lukuun saattoi jäädä pieni pyöristysvirhe. Neuroverkon käyttämät luvut eivät muuttuneet korjauksessa. Päätöspuu saattoi sen sijaan jakaa hevoset eri ryhmiin.</p>
    <p>Korjauksen jälkeen uudelleen opetetun yhdistelmän ykkösvalinta vaihtui ${num(y.choices.valid-y.choices.agree)} lähdössä. Näistä alkuperäinen osui ${num(y.choices.second)} ja uusinta ${num(y.choices.first)} kertaa.</p>`+
    body(['Osumat','1. koe','2. koe','3. koe'],results)+
    note(`Samat ${num(n)} lähtöä eri alkuarvoilla. Yhdistelmässä vaihdettiin vain päätöspuun alkuarvoa ja laskettiin painot uudelleen aiemmista lähdöistä. Kokeita ei käytetty mallin valintaan.`)+
    summary(`Kuuden arvion verkon ero syvempään CatBoostiin oli keskimäärin ${signed(contrast.mean*100,2)} prosenttiyksikköä (95 %:n luottamusväli ${interval(contrast)}).`)+
    note(`Yhdistelmän ja yhden verkon välillä ei ollut selvää eroa voittajan valinnassa. Yhdistelmän ero oli ${signed(s.combination_net.all.hit.mean*100,2)} prosenttiyksikköä (95 %:n luottamusväli ${interval(s.combination_net.all.hit)}).`));
}
if(data.tree_memory){
  const tree=data.tree_memory;
  const rows=[['baseline','Vain voittaja'],['starts','Lisäksi 12 starttia'],
    ['support','Voittaja ja kannatus'],['starts_support','Kannatus ja 12 starttia']];
  el('pair-test').insertAdjacentHTML('beforeend','<details><summary>Auttoiko 12 aiemman startin historia CatBoostia?</summary>'+
    note('Syvempi CatBoost sai samat aiemmat startit kuin neuroverkko, kukin omissa sarakkeissaan. Toisessa kokeessa opetuksessa painotettiin voittajan lisäksi sitä, miten pelaajien kannatus jakautui. Lähdön omat kertoimet eivät olleet mukana ennusteessa.')+
    body(['Opetus','Osumat','Ero'],rows.map(([key,label])=>[
      label,hits(tree[key].all.hits),key==='baseline'?'–':signed(tree[key].all.hits-tree.baseline.all.hits)
    ]))+
    note(`Yksi opetuskerta kutakin vaihtoehtoa kohti. Samat ${num(tree.baseline.all.n)} kehityslähtöä vuosina 2022–2024. Vertailu tehtiin uudelleen pyöristyskorjauksen jälkeen.`)+'</details>');
}
if(data.guidance){
  const s=data.guidance;
  const rows=[['full','Laaja verkko'],['guided','Laaja ja aiemmat ennusteet'],
    ['portable','Kevyemmät lähtötiedot'],['portable_guided','Lisäksi aiemmat ennusteet'],
    ['portable_small','Pienempi verkko'],['portable_small_guided','Lisäksi aiemmat ennusteet']];
  el('models').insertAdjacentHTML('beforeend','<details><summary>Voiko pieni verkko oppia toisen mallin ennusteista?</summary>'+
    note('Lisäkokeessa opetus perustui osittain neljän verkon aiempiin arvioihin. Arviot tehtiin aina kyseistä kilpailupäivää edeltäneillä tuloksilla. Vertailuverkko oppi samoista toteutuneista tuloksista ilman näitä arvioita.')+
    body(['Verkko','Osumat','Osuvuus'],rows.map(([k,label])=>{
      const xs=s.results[k].hits;
      const mean=xs.reduce((a,b)=>a+b)/xs.length;
      return [label,num(mean,1),pct(mean/s.n)];
    }))+
    note(`Keskiarvo kolmesta opetuskerrasta ${num(s.n)} kehityslähdössä. Kevyemmissä malleissa oli 442 lähtötietoa, laajassa 1 133. Kaikki opettelivat myös arvioimaan pelaajien kannatusta.`)+'</details>');
}
if(data.cadence){
  const c=data.cadence;
  const rules=[['fixed','Vain alussa'],['annual','Vuosittain'],['semiannual','Puolivuosittain'],
    ['quarterly','3 kk välein'],['after_500','500 lähdön välein']];
  text('cadence',body(['Uusi opetus','Kertoja','Osumat','Osuvuus'],rules.map(([k,label])=>
    [label,num(c[k].dates.length),num(c[k].all.hits),pct(c[k].all.hit)]))+
    note(`Erillinen koe yhdessä neuroverkossa vuosina 2023–2024. Jokainen vaihtoehto sai päivittäin käyttöönsä tuoreimman kilpailuhistorian. Vain uuden opetuksen ajankohta vaihteli. Lähdöt arvioitiin samoina päivinä (${num(c.fixed.all.n)} lähtöä).`)+
    summary(`Opetus 500 lähdön välein muutti osuvuutta ${signed(c.after_500.delta.hit.mean*100,2)} prosenttiyksikköä pelkkään alkuopetukseen verrattuna. 95 %:n luottamusväli on ${interval(c.after_500.delta.hit)}.`));
  const refresh=data.refresh;
  el('cadence').insertAdjacentHTML('beforeend','<h3>Valittu yhdistelmä vuosina 2025 ja 2026</h3>'+
    body(['Uusi opetus','Osumat','Osuvuus'],rules.slice(0,3).map(([k,label])=>
      [label,hits(refresh[k].all.hits),pct(refresh[k].all.hit)]))+
    note(`Ensimmäinen opetus kattoi vuoden 2024 loppuun mennessä ajetut lähdöt. Myöhemmin lisättiin siihen asti päättyneet lähdöt. Yhdistelmän painot pidettiin samoina. Päävertailu perustuu ensimmäiseen opetukseen.`)+
    note(`Puolivuosittaisen opetuksen ero alkuperäiseen oli ${signed(refresh.semiannual.delta.hit.mean*100,2)} prosenttiyksikköä (95 %:n luottamusväli ${interval(refresh.semiannual.delta.hit)}).`));
  const speed=data.speed;
  const ms=v=>num(v,1)+' ms';
  const row=([s,label])=>[label,ms(s.field.median_ms),ms(s.field.p95_ms)];
  const winOnly = {field:speed.final.winner_field};
  text('runtime',body(['Malli','Mediaani','95 % alle'],[[speed.small,'Pieni verkko'],[speed.portable,'Kevyt verkko'],
    [speed.main,'Yksi laaja verkko'],[speed.six,'Kuuden arvion verkko'],[winOnly,'Yhdistelmä, vain voitto'],[speed.final,'Yhdistelmä, kaikki arviot']].map(row))+
    note(`Paikallinen testi palvelimen käyttörajoilla. Mittaus kattaa vain ennusteen laskennan valmiista lähtötiedoista. Pienetkin erot voivat johtua koneen kuormasta. Kullakin mallilla tehtiin ${num(speed.final.field.n)} mittausta.`)+
    summary(`Kaikki ${num(speed.final.races)} lähtöä kerralla veivät yhdistelmältä tavallisesti ${ms(speed.final.batch.median_ms)}. Pelkkien voittajien arviointiin kului ${ms(speed.final.winner_batch.median_ms)}.`)+
    '<details><summary>CatBoost ja neuroverkko samalla suorittimella</summary>'+
    body(['Malli','1 lähtö',num(speed.final.races)+' lähtöä'],[['bench-incumbent','Nykyinen CatBoost'],['bench-expanded','Syvempi CatBoost'],
      ['bench-six','Kuuden arvion verkko'],['forecast','Yhdistelmä']].map(([key,title])=>{
        const x=data.comparison[key];
        const single=x.winner_field??x.field;
        const batch=x.winner_batch??x.batch;
        return [title,ms(single.median_ms),ms(batch.median_ms)];
      }))+
    note('Voittajan arviointi samoista lähdöistä. Luvut ovat mediaaneja. Tämä neljän mallin vertailu tehtiin yhdellä säikeellä suoraan työasemalla.')+'</details>'+
    `<details><summary>Myös taustatietojen laskenta</summary>
     <p>Kevyellä verkolla yhden lähdön tietojen kokoaminen ja ennustaminen vei tyypillisesti ${num(data.replay.single_ms[0],1)} ms. 95 % laskennoista valmistui ${num(data.replay.single_ms[1],1)} millisekunnissa. Mukana olivat ${num(data.replay.fields)} lähtöä, joista kukin käsiteltiin ${num(data.replay.repeats)} kertaa.</p>
     <p>Historian kokoaminen alusta kesti ${num(data.replay.history_seconds)} sekuntia. Mittaus tehtiin paikallisesti. Se ei sisällä verkkoliikennettä eikä tietokannan käyttöä.</p></details>`);
  const rebuild=data.rebuild;
  const training=data.training;
  const full=data.full_training;
  const allTraining=full?`<p>Kuuden arvion verkon opetus kaikilla ${num(full.n)} vahvistetulla lähdöllä vei ${num(full.seconds/60,1)} minuuttia. Laskenta tehtiin työasemalla käyttäen samoja suoritin- ja muistirajoja kuin palvelimella.</p>`:'';
  const trainNote=training?`<p>Kuuden arvion verkon opetus ilman näytönohjainta kesti ${num(training.seconds/60,1)} minuuttia. Pakatuilla tiedoilla se löysi ${hits(training.hits)} voittajaa ${num(training.n)} kehityslähdöstä. Koko yhdistelmän opetusta ei mitattu tässä kokeessa.</p>`:'';
  const stream=data.stream?.sport;
  const bounded=stream?`<p>Kun tietoja kirjoitettiin levylle pienissä erissä, raskaimman vaiheen muistinkäyttö laski ${num(stream.before.peak_bytes/2**20)}:stä ${num(stream.after.peak_bytes/2**20)} mebitavuun. Vaihe kesti ${num(stream.after.seconds)} sekuntia aiemman ${num(stream.before.seconds)} sekunnin sijaan. Laskentatulos pysyi samana.</p>`:'';
  el('runtime').insertAdjacentHTML('beforeend',`<details><summary>Kuinka raskas koko laskenta on?</summary>
    <p>Laajan yhdistelmän lähtötietojen laskenta arkistosta ja ${num(rebuild.fields)} lähdön ennustaminen vei yhteensä ${num(rebuild.stages.corrected_seconds/60,1)} minuuttia. Laskenta käytti enimmillään ${num(rebuild.stages.peak_bytes/2**30,2)} GiB muistia. Rajana oli 2,25 GiB.</p>
    <p>Vertailussa oli ${num(rebuild.starters)} hevosta. Uudelleen lasketuissa ennusteissa ykkösvalinta vaihtui ${num(rebuild.winners)} kertaa. Kokeessa käytettiin aiempia ennusteita ja valmista mallia.</p>${bounded}${trainNote}${allTraining}</details>`);
  if(data.cpu_comparison){
    const c=data.cpu_comparison.test.all;
    el('runtime').insertAdjacentHTML('beforeend','<details><summary>Miten opetus ilman näytönohjainta onnistui?</summary>'+
      note(`Kuuden arvion verkko opetettiin uudelleen vuoden 2024 loppuun asti kertyneillä tuloksilla. Tietoja pakattiin ja käsiteltiin pienemmissä erissä muistin säästämiseksi. Vertailussa on ${num(c.cpu.n)} myöhempää lähtöä.`)+
      body(['Malli','Osumat','Osuvuus'],[
        ['Verkko, suoritin',c.cpu],['Verkko, näytönohjain',c.leader.scores],['Syvempi CatBoost',c.expanded.scores]
      ].map(([label,score])=>[label,hits(score.hits),pct(score.hit)]))+
      note(`Suorittimella opetetun verkon ero näytönohjaimella opetettuun oli ${signed(100*c.leader.delta.hit.mean,2)} prosenttiyksikköä (95 %:n luottamusväli ${interval(c.leader.delta.hit)}). Näytönohjainta ei tarvita valmiin verkon käyttöön.`)+'</details>');
  }
}else el('updates').remove();

const inventory = coverage.subsets;
const known = coverage.counts;
function coverageRows(unit,total,rows){
  return body(['Tiedon tyyppi',unit,'Osuus'],rows.map(([key,label])=>{
    const n=inventory[key], fraction=n/total;
    return [label,num(n),`<span class="coverage-share">${pct(fraction,1)}<span aria-hidden="true" style="--portion:${fraction*100}%"></span></span>`];
  }));
}
text('coverage',metrics([['Lähtöjä',num(inventory.n)],['Startteja',num(inventory.starters)],['Hevosia',num(known.horse)],['Ohjastajia',num(known.driver)],['Valmentajia',num(known.trainer)]])+
  `<p>Arkistotestissä arvioitiin ${num(archive.aggregate.n)} lähtöä. Kaikki voittajakertoimet löytyivät ${num(archive.aggregate.matched)} lähdöstä. Testijakson ${dateSpan} ennusteet laskettiin erikseen valitulla mallilla.</p>`+
  '<details><summary>Kuinka kattavia tiedot ovat?</summary>'+
  '<div class="half"><div>'+
  coverageRows('Lähtöjä',inventory.n,[['prize','Ensimmäinen palkinto'],['podium','Kolme ensimmäistä tiedossa'],
    ['surface','Radan kunto'],['early','Hevonen ensimmäisessä väliajassa'],['market','Kaikki voittajakertoimet'],
    ['ceiling','Sarjan enimmäisvoittosumma'],['same','Sama kokoonpano ennen lähtöä']])+
  '</div><div>'+
  coverageRows('Startteja',inventory.starters,[['gear','Etukenkien käyttö kirjattu'],['sulky','Jenkkikärryjen käyttö kirjattu'],['profiles','Syntymävuosi']])+
  note(`Lähtö lasketaan kerran, startti kerran jokaista mukana ollutta hevosta kohti. Varustetiedoissa mukana ovat sekä kyllä- että ei-vastaukset.`)+
  note(`Videolinkki oli merkitty ${num(inventory.video_link)} lähtöön. Linkistä ei voi päätellä, voiko videota katsoa tai käyttää tutkimuksessa. Videoita ei ladattu.`)+
  '</div></div></details>'+
  `<details><summary>Mitä hevosista ja lähtötilanteesta tiedetään?</summary>`+
  `<p>Ikä ja molemmat vanhemmat tiedettiin ${num(known.profile)} hevosesta. Tunnistetuista ${num(known.parents)} vanhemmasta ${num(known.parents_raced)} oli myös itse kilpaillut aineiston lähdöissä.</p>`+
  `<p>Ensimmäisen väliajan yhteydessä mainittu hevonen voitti ${pct(inventory.early_win/inventory.early,1)} lähdöistä. Havaintoja oli ${num(inventory.early)}. Väliajat eivät kerro kaikkien hevosten paikkoja matkan aikana.</p>`+
  `<p>Ennen lähtöä tallennettu kokoonpano vastasi tuloksiin kirjattua ${num(inventory.same)} lähdössä. Näissä ${num(coverage.pre.gear_changed)} startissa ${num(coverage.pre.active)}:sta varustetiedot muuttuivat. Uusi malli käyttää aiempien kilpailujen varustetietoja.</p></details>`+
  `<details><summary>Testin rajaukset</summary><p>Mukaan hyväksyttiin lähdöt, joissa oli yksi vahvistettu voittaja ja vähintään kaksi startannutta hevosta. Pois jääneet hevoset on rajattu ulkopuolelle. Saman päivän tuloksia ei käytetty ennustamiseen.</p>`+
  `<p>Useimmista lähdöistä on käytössä vain jälkikäteen päivitetty osallistujaluettelo. Myöhempiä korjauksia ei voi aina tunnistaa. Tämä on historiallinen arvio, eikä se kerro suoraan ennen lähtöä julkaistujen ennusteiden osuvuudesta.</p>`+
  `<p>Mallien valintaan käytettiin vuoden 2024 loppuun mennessä ajettuja lähtöjä. Joitakin erillisiä kokeita, kuten säätietojen vertailuja, tehtiin myös vuosien 2025 ja 2026 aineistolla.</p></details>`);
if(data.check){
  const check=data.check;
  const skipped=Object.entries(data.excluded).filter(([key])=>key!=='eligible').reduce((n,[,v])=>n+v,0);
  el('coverage').insertAdjacentHTML('beforeend',`<details><summary>Mitkä lähdöt jäivät pois?</summary>
    <p>Arkistossa oli ${num(inventory.n+skipped)} lähtöä. Päävertailun ulkopuolelle jäi ${num(skipped)}, joista ${num(data.excluded.unsupported_type)} oli muita lähtötyyppejä, kuten koe- tai opetuslähtöjä. Lopuista puuttui vahvistettu tulos, yksiselitteinen voittaja tai kelvolliset lähtötiedot.</p></details>
    <details><summary>Voiko lopputulos vaikuttaa ennusteeseen?</summary>
    <p>Kokeessa poistettiin tulokset, kertoimet, väliajat, varustetiedot ja toteutunut sää koko päivältä ${humanDate(check.day)}. Kaikkien ${num(check.starters)} lähtijän tiedot pysyivät samoina kaikissa ${num(check.fields)} lähdössä, kun ne laskettiin uudelleen ilman näitä tietoja.</p>
    <p>Kaikki ${num(check.pointers)} viittausta hevosten aiempiin startteihin johtivat aiemmille päiville. Koe perustui lopulliseen kokoonpanoon, joten se ei kata poisjääntejä tai muita viime hetken muutoksia.</p></details>`);
}
if(data.cadence){
  const models=data.weights;
  el('models').insertAdjacentHTML('beforeend',`<details><summary>Miten yhdistelmä valittiin?</summary>
  <p>Ensin kokeiltiin ${num(research.distinct_specs)} eri malliasetusta. Sopivimmat yhdistelmät valittiin sen perusteella, montako voittajaa ne löysivät vuosien 2023 ja 2024 lähdöistä. Tasatilanteessa suosittiin tarkempia todennäköisyyksiä.</p>
  <p>Valitussa yhdistelmässä on ${num(models)} neuroverkko${models===1?'':'a'}. Päätöspuut arvioivat myös sijoittumista, laukkaa, hylkäystä ja keulapaikkaa.</p></details>`);
}
const old = data.previous;
const oldKeys = ['paired','market'];
text('original',note('Aiempi aineisto kattaa vuodet 2025–2026 19.12.2026 asti. Laskenta käyttää aiemmin tallennettuja historiallisia ennusteita.')+
  body(['Osuma','Aiempi malli','Peli­suosikki'],[['hits','Voittaja oikein'],...placeLabels].map(([key,label])=>[label,...oldKeys.map(k=>{
    const v=old[(key==='hits'?'win/':'podium/')+k];
    return key==='overlap'?num(v[key]/v.n,2):pct(v[key]/v.n);
  })]))+
  note(`${num(old['win/market'].n)} voittajavertailua ja ${num(old['podium/market'].n)} kolmen parhaan vertailua.`));
