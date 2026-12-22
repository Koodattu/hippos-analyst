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
const pair = (label,value) => `<div><dt>${e(label)}</dt><dd>${e(count(value))}</dd></div>`;
const bar = (value,max,cls='') => `<svg class="measure ${cls}" viewBox="0 0 100 1" preserveAspectRatio="none" aria-hidden="true"><rect width="${max ? 100*value/max : 0}" height="1"/></svg>`;
function measure(label,value,total,cls='',missing=false) {
  return `<div class="measured ${cls}"><span>${e(label)}</span><strong>${e(ratio(value,total))}</strong>
    ${bar(value,total)}<small>${count(value)} / ${count(total)} ${missing && total>value ? ' · '+e(t.missingCount(count(total-value))) : ''}</small></div>`;
}

function collection(data, tracks, dateText) {
  const {pending,refreshes,isolated,isolated_count,blocking,paused,cooling,new_days_week,successes_day} = data;
  const queued = Object.values(pending).reduce((a,b)=>a+b,0);
  const state = paused ? t.pausedHint : blocking ? t.failedHint(blocking) : cooling ? t.cooling : '';
  return `<section class="panel"><h2>${e(t.archiveProgress)}</h2>
    ${state ? `<p class="attention" role="status">${e(state)}</p>` : ''}
    <dl class="counts">${pair(t.successDay,successes_day)}${pair(t.firstDays,new_days_week)}
      ${pair(t.queueNow,queued)}${queued ? pair(t.queueRefresh,refreshes) : ''}</dl>
    ${queued ? `<p>${Object.entries(pending).map(([kind,n])=>e(t.jobKinds[kind] || (kind.startsWith('toto_')?t.totoTitle:t.otherJobs))+' '+count(n)).join(' · ')}</p>` : ''}
    <p>${!state && new_days_week ? e(t.yearEstimate(count(Math.ceil(365*7/new_days_week))))+' ' : ''}${e(t.queueNote)}</p>
    ${isolated_count ? `<details class="gaps" open><summary>${e(t.partialFailures(count(isolated_count)))}</summary>
      ${isolated.map(job=>`<p><a href="${e(route('calendar',{from:job.date,to:job.date,day:job.date,course:job.track,number:job.number}))}">${e(dateText(job.date))} · ${e(tracks[job.track]||job.track)} · ${e(t.race(job.number))}</a><br>${e(job.duplicate?t.duplicateRunner:t.unavailableField)}</p>`).join('')}
      <p>${e(t.isolatedHint)}</p></details>` : ''}</section>`;
}

function annual(years) {
  const max = Math.max(...years.map(y=>y.races));
  return `<section class="panel"><h2>${e(t.annualRaces)}</h2><p>${e(t.annualNote)}</p>
    <div class="year-row chart-header">${t.annualColumns.map(x=>`<span>${e(x)}</span>`).join('')}</div>
    ${years.map(y=>`<a class="year-row" href="${e(route('calendar',{from:y.first,to:y.last}))}">
      <b>${e(y.year)}</b><span>${count(y.days)}</span><span>${bar(y.races,max)}${count(y.races)}</span>
      <span>${count(y.results)}</span><span>${count(y.entries)}</span></a>`).join('')}
    <p>${e(t.annualResults)}</p></section>`;
}

export function coverageReport(data, tracks, dateText) {
  const totals = [data.races,data.entries,data.horses,data.meetings,data.tracks,data.roles.driver||0,data.roles.trainer||0,data.photos];
  return `<div class="report">
    <dl class="inventory">${totals.map((n,i)=>pair(t.archiveTotals[i],n)).join('')}</dl>
    <div class="report-grid">
      <section class="panel"><h2>${e(t.knownCoverage)}</h2>
        ${measure(t.calendarSpan,data.days,data.span,'',true)}
        ${data.gaps?.length ? `<p>${e(t.recentGaps)} · ${data.gaps.map(gap=>e(gap.first===gap.last
          ? dateText(gap.first) : dateText(gap.first)+'–'+dateText(gap.last))).join(', ')}</p>` : ''}
        ${measure(t.listedMeetings,data.lists,data.meetings,'',true)}
        ${measure(t.listedFields,data.fields,data.races,'',true)}
        ${measure(t.reportedResults,data.results,data.races,'',true)}
        ${measure(t.detailedProfiles,data.profiles,data.horses,'',true)}
        <p>${e(t.archiveLimit)}</p>
      </section>
      ${collection(data,tracks,dateText)}
    </div>
    ${data.years.length ? annual(data.years) : ''}
    <p>${e(t.archiveScope)}</p>
    <a class="button" href="#/coverage?offset=0">${e(t.dayDetails)}</a>
    <a class="button" href="#/predictions">${e(t.archiveEligible)} · ${count(data.eligible)}</a>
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
  const models = [...(neural?[[t.neural,'net_','net',s.net_interval]]:[]),
    ...(expanded?[[t.cat5,'v5_','v5',s.v5_interval]]:[]),[t.cat,'','',s.groups.interval]];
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
    <div class="report-grid">
      <section class="panel"><h2>${e(t.studyMarket)}</h2>
        ${matched(s)}
        ${s.matched ? `${models.map(([model,prefix,,interval])=>`<strong>${e(t.studyGap(model,points(100*(s[prefix+'model_hits']-s.market_hits)/s.matched)))}</strong>
          <p>${e(t.studyInterval(...interval.map(v=>points(100*v))))}</p>`).join('')}
        <p>${e(t.studyLoss(losses.map(([label,value])=>label+' '+count(value/s.matched)).join(' · ')))}</p>` : e(t.noMarket)}
        <p>${e(t.studyOdds)}</p>
      </section>
      <section class="panel"><h2>${e(t.studyAll)}</h2>
        ${scores(s,false)}
        <p>${e(t.studySince(dateText(s.blocks[0].first),dateText(block.last),count(s.n-s.matched)))}</p>
        <h3>${e(t.studyLatest(dateText(block.first),dateText(block.last)))}</h3>
        ${matched(recent)}
      </section>
    </div>
    <section class="panel"><h2>${e(t.studyBreakdown)}</h2>
      <nav class="study-nav" aria-label="${e(t.studyBreakdown)}">${Object.entries(axes).map(([id,label])=>
        `<a href="#/predictions?study=${id}" ${axis===id?'aria-current="page"':''}>${e(label)}</a>`).join('')}</nav>
      ${breakdown(true)}
      <p>${e(t.smallSamples)} ${e(t.studyMissing)}</p>
      <details><summary>${e(t.studyAll)}</summary>${breakdown(false)}</details>
    </section>
    <details class="panel"><summary>${e(t.studyMethod)}</summary>
      <p>${e(t.studyProtocol)}</p><p>${e(t.studyFeatures)}</p>
      ${neural ? `<p>${e(expanded?t.studyV5:t.studyNet(count(neural.reduce((n,b)=>n+b.scored,0)),count(s.n)))}</p>
        <p>${e(t.studyTrained)} · ${count(active.train.races)}</p>` : ''}
      <p>${e(t.studyVersion(active.id,dateText(active.train.start),dateText(active.train.end),count(active.train.runners)))}</p>
      <p>${e(t.studyPromotion)}</p>
      ${data.training ? `<p>${e(t.studyProgress(count(data.training.races),count(data.training.target),dateText(data.training.since)))}</p>` : ''}
      ${[...(neural?[[expanded?t.neural+' · '+t.cat5:t.neural,neural]]:[]),[t.cat,s.blocks]].map(([label,blocks])=>`<h3>${e(label)}</h3>
        <dl class="counts">${blocks.map(b=>pair(t.studyBlock(dateText(b.first),dateText(b.last),dateText(b.cutoff)),b.scored)).join('')}</dl>`).join('')}
    </details>
  </section>`;
}

function trend(rows,dateText) {
  const weekly = rows[0].weekly;
  const rate = (n,total,cls) => `<span>${bar(n,total,cls)}${e(ratio(n,total))}</span>`;
  return `<section class="panel"><h2>${e(weekly?t.weeklyHits:t.monthlyHits)}</h2>
    <div class="trend-row chart-header">${[t.periodStarts,t.modelPick,t.favorite,t.matchedRaces].map(s=>`<span>${e(s)}</span>`).join('')}</div>
    ${rows.map(row=>`<div class="trend-row"><time datetime="${e(row.first)}">${e(weekly?dateText(row.first):row.first.slice(0,7))}</time>
      ${rate(row.model,row.races,'')}${rate(row.market,row.races,'market')}<span>${count(row.races)}</span></div>`).join('')}
    <p>${e(t.smallSamples)}</p></section>`;
}

export function liveComparison(paired) {
  if (!paired) return '';
  const {expanded}=paired;
  const current = expanded?.races ? expanded : paired;
  const bars = x => measure(t.neural,x.neural,x.races,'net')
    + (x.cat5!=null ? measure(t.cat5,x.cat5,x.races,'v5') : '')
    + measure(t.cat,x.cat,x.races)+measure(t.marketPick,x.market,x.races,'market');
  return `<section class="panel report live-comparison"><h2>${e(t.threePicks)}</h2>
    ${current.races ? bars(current) : expanded ? '' : `<p>${e(t.waitingPairs)}</p>`}
    <p>${e(t.neuralSaved(count(paired.saved)))} ${expanded?e(t.cat5Saved(count(expanded.saved))):''}
      ${current.races?e(t.pairedNote):''}</p>
    ${expanded && !expanded.races ? `<p>${e(t.waitingCat5)}</p>` : ''}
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
    <div class="report-grid">
      <section class="panel"><h2>${e(t.matchedPicks)}</h2>
        ${c.races?`${measure(t.modelPick,c.model,c.races)}${measure(t.favorite,c.market,c.races,'market')}
          <strong>${e(t.scoreGap(points(100*(c.model-c.market)/c.races)))}</strong>
          <p>${e(t.matchedNote(count(c.races)))}</p>`:s.evaluated?`<p>${e(t.noMarket)}</p>`:`<p>${e(t.predictionNoResults)}</p>`}
        ${s.evaluated>c.races ? measure(t.allModelHits,s.hits,s.evaluated) : ''}
      </section>
      <section class="panel"><h2>${e(t.predictionScope)}</h2>
        <dl class="counts">${pair(t.analyzed,s.saved)}${pair(t.predictionEligible,s.eligible)}
          ${pair(t.noResultMatch,s.saved-s.eligible+absent)}
          ${pair(t.missingEstimate,absent)}
          ${pair(t.rejected,s.unscored-absent)}</dl>
        ${measure(t.scoredRatio,s.evaluated,s.eligible)}
        <p>${e(t.scoreScope)} ${s.after_fit!=null?e(t.afterFit(count(s.after_fit))):''}</p>
        ${Object.keys(data.excluded).length?`<details><summary>${e(t.predictionExcluded)}</summary><dl class="counts">${Object.entries(data.excluded).map(([key,n])=>pair(t.predictionReasons[key]||t.unknown,n)).join('')}</dl></details>`:''}
      </section>
    </div>
    ${s.evaluated?`<div class="${c.races?'report-grid':''}">
      ${c.races?trend(s.timeline,dateText):''}
      <section class="panel"><h2>${e(t.rankTitle)}</h2>
        ${s.ranks.map((n,i)=>measure(t.rankBands[i],n,s.evaluated)).join('')}
        <p>${e(t.rankHint(count(s.evaluated)))}</p>
      </section></div>`:''}
  </div>`;
}
