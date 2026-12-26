import { escapeHtml as e, route } from './model.mjs';
import { fi as t } from './locales/fi.mjs';

const count = new Intl.NumberFormat('fi-FI', {maximumFractionDigits:2}).format;
const percent = new Intl.NumberFormat('fi-FI', {style:'percent',maximumFractionDigits:1}).format;
const points = new Intl.NumberFormat('fi-FI', {maximumFractionDigits:1,signDisplay:'exceptZero'}).format;
const precise = new Intl.NumberFormat('fi-FI', {style:'percent',maximumFractionDigits:3}).format;
function ratio(value,total) {
  if (!total) return t.unknown;
  const rate = value/total;
  if (value < total && rate >= .999995) return '< 100 %';
  return rate >= .9995 ? precise(rate) : percent(rate);
}
// The definition behind a heading opens as a tooltip.
const title = (text,tip='',tag='h2') => `<${tag}${tip ? ` data-tip="${e(tip)}" tabindex="0"` : ''}>${e(text)}</${tag}>`;
const pair = (label,value) => `<div><dt>${e(label)}</dt><dd>${e(count(value))}</dd></div>`;
const bar = (value,max,cls='') => `<svg class="measure ${cls}" viewBox="0 0 100 1" preserveAspectRatio="none" aria-hidden="true"><rect width="${max ? 100*value/max : 0}" height="1"/></svg>`;
function measure(label,value,total,cls='',missing=false) {
  return `<div class="measured ${cls}"><span>${e(label)}</span><strong>${e(ratio(value,total))}</strong>
    ${bar(value,total)}<small>${count(value)} / ${count(total)} ${missing && total>value ? ' · '+e(t.missingCount(count(total-value))) : ''}</small></div>`;
}

function collection(data) {
  const {pending,refreshes,blocking,paused,cooling,new_days_week,successes_day} = data;
  const queued = Object.values(pending).reduce((a,b)=>a+b,0);
  const state = paused ? t.pausedHint : blocking ? t.failedHint(blocking) : cooling ? t.cooling : '';
  return `<section class="section"><h2>${e(t.archiveProgress)}</h2>
    ${state ? `<p class="attention" role="status">${e(state)}</p>` : ''}
    <dl class="counts">${pair(t.successDay,successes_day)}${pair(t.firstDays,new_days_week)}
      ${pair(t.queueNow,queued)}${queued ? pair(t.queueRefresh,refreshes) : ''}
      ${Object.entries(pending).map(([kind,n])=>pair(t.jobKinds[kind] || (kind.startsWith('toto_')?t.totoTitle:t.otherJobs),n)).join('')}</dl></section>`;
}

function failures({isolated,isolated_count}, tracks, dateText) {
  if (!isolated_count) return '';
  return `<section class="section"><h2>${e(t.partialFailures(count(isolated_count)))}</h2>${[true,false].map(duplicate=>{
    const jobs = isolated.filter(job=>!!job.duplicate===duplicate);
    return jobs.length ? `<p>${e(duplicate?t.duplicateRunner:t.unavailableField)}</p><ul class="gaps">${jobs.map(job=>`<li><a href="${e(route('calendar',{from:job.date,to:job.date,day:job.date,course:job.track,number:job.number}))}"><b>${e(dateText(job.date))}</b> ${e(tracks[job.track]||job.track)}, ${e(t.race(job.number).toLowerCase())}</a></li>`).join('')}</ul>` : '';
  }).join('')}</section>`;
}

function annual(years) {
  const max = Math.max(...years.map(y=>y.races));
  return `<section class="section"><h2>${e(t.annualRaces)}</h2>
    <div class="year-row chart-header">${t.annualColumns.map((x,i)=>`<span ${i===3?`data-tip="${e(t.annualResults)}" tabindex="0"`:''}>${e(x)}</span>`).join('')}</div>
    ${years.map(y=>`<a class="year-row" href="${e(route('calendar',{from:y.first,to:y.last}))}">
      <b>${e(y.year)}</b><span>${count(y.days)}</span><span>${bar(y.races,max)}${count(y.races)}</span>
      <span>${count(y.results)}</span><span>${count(y.entries)}</span></a>`).join('')}</section>`;
}

export function coverageReport(data, tracks, dateText) {
  const totals = [data.races,data.entries,data.horses,data.meetings,data.tracks,data.roles.driver||0,data.roles.trainer||0,data.photos];
  return `<div class="report">
    <dl class="inventory">${totals.map((n,i)=>pair(t.archiveTotals[i],n)).join('')}</dl>
    <div class="coverage-grid"><div>
      <section class="section"><h2>${e(t.knownCoverage)}</h2>
        ${measure(t.calendarSpan,data.days,data.span,'',true)}
        ${data.gaps?.length ? `<p>${e(t.recentGaps)} · ${data.gaps.map(gap=>e(gap.first===gap.last
          ? dateText(gap.first) : dateText(gap.first)+'–'+dateText(gap.last))).join(', ')}</p>` : ''}
        ${measure(t.listedMeetings,data.lists,data.meetings,'',true)}
        ${measure(t.listedFields,data.fields,data.races,'',true)}
        ${measure(t.reportedResults,data.results,data.races,'',true)}
        ${measure(t.detailedProfiles,data.profiles,data.horses,'',true)}
      </section>
      ${collection(data)}${failures(data,tracks,dateText)}</div>
      ${data.years.length ? annual(data.years) : ''}</div>
  </div>`;
}

export function study(data, split, tracks, dateText) {
  const active = data.versions?.[0], s = data.simulation;
  if (!s || !active) return '';
  const axes = t.studyAxes;
  const axis = Object.hasOwn(axes,split) ? split : 'year';
  const display = key => ({breed:t.breeds,track:tracks,type:t.studyKinds,discipline:t.predictionDisciplines})[axis]?.[key]
    || (axis==='distance' ? key+' m' : key);
  const items = Object.entries(s.groups[axis]).sort(([a,x],[b,y])=>
    axis==='year' ? Number(b)-Number(a) : axis==='distance' ? Number(a)-Number(b) : y.n-x.n);
  const metric = (n,total,cls='') => `<span>${bar(n,total,cls)}${e(ratio(n,total))}</span>`;
  const block = s.blocks.at(-1), recent = s.last_block;
  const neural = s.net_blocks, expanded = s.v5_blocks;
  const models = [...(neural?[[t.neural,'net_','',s.net_interval]]:[]),
    ...(expanded?[[t.cat5,'v5_','',s.v5_interval]]:[]),[t.cat,'','',s.groups.interval]];
  const scores = (x,priced) => models.map(([label,prefix,cls])=>
    measure(label,x[prefix+(priced?'model_hits':'hits')],priced?x.matched:x.n,cls)).join('');
  const matched = x => scores(x,true)+measure(t.marketPick,x.market_hits,x.matched,'market');
  const breakdown = priced => {
    const labels = [axes[axis], priced?t.matchedRaces:t.studyTotal, ...models.map(([label])=>label),
      ...(priced?[t.studyFavourite]:[])];
    return `<div class="study-table metrics-${labels.length-2}">
      <div class="study-row chart-header">${labels.map(x=>`<span>${e(x)}</span>`).join('')}</div>
      ${items.map(([key,x])=>{
        const n = priced ? x.matched : x.n;
        return `<div class="study-row"><b>${e(display(key))}</b><span>${count(n)}</span>
          ${models.map(([,prefix,cls])=>metric(x[prefix+(priced?'model_hits':'hits')],n,cls)).join('')}${priced?metric(x.market_hits,n,'market'):''}</div>`;
      }).join('')}</div>`;
  };
  const losses = models.map(([label,prefix])=>[label,s[prefix+'model_loss']]);
  losses.push([t.studyPriceLoss,s.market_loss]);
  return `<section class="report study">
    <dl class="inventory">
      ${neural ? pair(expanded?t.studyExpanded:t.studyNetTotal,neural.reduce((n,b)=>n+b.scored,0)) : pair(t.studyTrained,active.train.races)}
      ${pair(expanded?t.studyShared:neural?t.studyCommon:t.studyReplayed,s.n)}
      ${pair(t.studyPriced,s.matched)}${pair(t.studyWarmup,s.warmup)}
    </dl>
    <div class="report-grid thirds">
      <section class="section">${title(t.studyMarket,t.studyOdds)}
        ${matched(s)}
        ${s.matched ? `<dl class="counts">${models.map(([model,prefix,,interval])=>`<div data-tip="${e(t.studyInterval(...interval.map(v=>points(100*v))))}"><dt>${e(t.studyGap(model))}</dt><dd>${e(t.points(points(100*(s[prefix+'model_hits']-s.market_hits)/s.matched)))}</dd></div>`).join('')}</dl>` : `<p>${e(t.noMarket)}</p>`}
      </section>
      <section class="section"><h2>${e(t.studyAll)}</h2>
        ${scores(s,false)}
        ${s.matched ? `${title(t.predictionMetrics,t.lossTip,'h3')}<dl class="counts">${losses.map(([label,value])=>pair(label,value/s.matched)).join('')}</dl>` : ''}
      </section>
      <section class="section"><h2>${e(t.studyLatest(dateText(block.first),dateText(block.last)))}</h2>
        ${matched(recent)}
      </section>
    </div>
    <section class="section"><div class="toolbar"><h2>${e(t.studyBreakdown)}</h2>
      <nav class="tabs" aria-label="${e(t.studyBreakdown)}">${Object.entries(axes).map(([id,label])=>
        `<a href="#/predictions?study=${id}" ${axis===id?'aria-current="page"':''}>${e(label)}</a>`).join('')}</nav></div>
      ${breakdown(true)}
      <details><summary>${e(t.studyAll)}</summary>${breakdown(false)}</details>
    </section>
    <details class="section"><summary>${e(t.studyMethod)}</summary>
      <p>${e(t.studyProtocol)}</p>
      <dl class="counts">${neural ? pair(t.studyTrained,active.train.races) : ''}
      ${data.training ? `<div><dt>${e(t.studyProgress(dateText(data.training.since)))}</dt><dd>${count(data.training.races)} / ${count(data.training.target)}</dd></div>` : ''}</dl>
      <div class="report-grid">${[...(neural?[[expanded?t.neural+', '+t.cat5:t.neural,neural]]:[]),[t.cat,s.blocks]].map(([label,blocks])=>`<section><h3>${e(label)}</h3>
        <dl class="counts">${blocks.map(b=>pair(t.studyBlock(dateText(b.first),dateText(b.last),dateText(b.cutoff)),b.scored)).join('')}</dl></section>`).join('')}</div>
    </details>
  </section>`;
}

function trend(rows,dateText) {
  const weekly = rows[0].weekly;
  const rate = (n,total,cls) => `<span>${bar(n,total,cls)}${e(ratio(n,total))}</span>`;
  return `<section class="section"><h2>${e(weekly?t.weeklyHits:t.monthlyHits)}</h2>
    <div class="trend-row chart-header">${[t.periodStarts,t.modelPick,t.favorite,t.matchedRaces].map(s=>`<span>${e(s)}</span>`).join('')}</div>
    ${rows.map(row=>`<div class="trend-row"><time datetime="${e(row.first)}">${e(weekly?dateText(row.first):row.first.slice(0,7))}</time>
      ${rate(row.model,row.races,'')}${rate(row.market,row.races,'market')}<span>${count(row.races)}</span></div>`).join('')}</section>`;
}

export function liveComparison(paired) {
  if (!paired) return '';
  const {expanded}=paired;
  const current = expanded?.races ? expanded : paired;
  const bars = x => `<div class="measures">${measure(t.neural,x.neural,x.races)
    + (x.cat5!=null ? measure(t.cat5,x.cat5,x.races) : '')
    + measure(t.cat,x.cat,x.races)+measure(t.marketPick,x.market,x.races,'market')}</div>`;
  return `<section class="section report live-comparison">${title(t.threePicks,t.pairedNote)}
    ${current.races ? bars(current) : `<p>${e(expanded ? t.waitingCat5 : t.waitingPairs)} ${e(t.neuralSaved(count(paired.saved)))}</p>`}
    ${current.races<paired.races ? `<details><summary>${e(t.previousPairs)}</summary>${bars(paired)}</details>` : ''}
  </section>`;
}

export function predictionReport(data,dateText) {
  if (!data.model_id) return `<p>${e(t.noModel)}</p>`;
  const s=data.summary, c=s.comparison, absent=data.excluded.no_prediction || 0;
  const modes=['forecast','backtest'].map(mode=>{
    const span=data.inventory[mode];
    return `<a class="mode-record" href="#/predictions?mode=${mode}" ${mode===data.mode?'aria-current="page"':''}>
      <strong>${e(mode==='forecast'?t.forecastMode:t.predictionBacktest)}</strong>
      <span>${span?e(dateText(span.first)+'–'+dateText(span.last)):e(t.unknown)}</span>
      <b>${e(t.forecastCount(count(span?.races||0)))}</b></a>`;
  }).join('');
  return `<div class="report">
    ${data.simulation?'':`<nav class="mode-records" aria-label="${e(t.modelRecords)}">${modes}</nav>`}
    <div class="report-grid thirds">
      <section class="section">${title(t.matchedPicks,c.races ? t.matchedNote : '')}
        ${c.races?`${measure(t.modelPick,c.model,c.races)}${measure(t.favorite,c.market,c.races,'market')}`:s.evaluated?`<p>${e(t.noMarket)}</p>`:`<p>${e(t.predictionNoResults)}</p>`}
        ${s.evaluated>c.races ? measure(t.allModelHits,s.hits,s.evaluated) : ''}
      </section>
      <section class="section"><h2>${e(t.predictionScope)}</h2>
        <dl class="counts">${pair(t.analyzed,s.saved)}${pair(t.predictionEligible,s.eligible)}
          ${pair(t.noResultMatch,s.saved-s.eligible+absent)}
          ${pair(t.missingEstimate,absent)}
          ${pair(t.rejected,s.unscored-absent)}</dl>
        ${measure(t.scoredRatio,s.evaluated,s.eligible)}
        ${Object.keys(data.excluded).length?`<details><summary>${e(t.predictionExcluded)}</summary><dl class="counts">${Object.entries(data.excluded).map(([key,n])=>pair(t.predictionReasons[key]||t.unknown,n)).join('')}</dl></details>`:''}
      </section>
      ${s.evaluated?`<section class="section">${title(t.rankTitle,t.rankHint)}
        ${s.ranks.map((n,i)=>measure(t.rankBands[i],n,s.evaluated)).join('')}
      </section>`:''}
    </div>
    ${c.races && s.timeline.length>1?trend(s.timeline,dateText):''}
  </div>`;
}
