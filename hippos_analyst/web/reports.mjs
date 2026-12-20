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

function trend(rows,dateText) {
  const weekly = rows[0].weekly;
  const rate = (n,total,cls) => `<span>${bar(n,total,cls)}${e(ratio(n,total))}</span>`;
  return `<section class="panel"><h2>${e(weekly?t.weeklyHits:t.monthlyHits)}</h2>
    <div class="trend-row chart-header">${[t.periodStarts,t.modelPick,t.favorite,t.matchedRaces].map(s=>`<span>${e(s)}</span>`).join('')}</div>
    ${rows.map(row=>`<div class="trend-row"><time datetime="${e(row.first)}">${e(weekly?dateText(row.first):row.first.slice(0,7))}</time>
      ${rate(row.model,row.races,'')}${rate(row.market,row.races,'market')}<span>${count(row.races)}</span></div>`).join('')}
    <p>${e(t.smallSamples)}</p></section>`;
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
    <nav class="mode-records" aria-label="${e(t.modelRecords)}">${modes}</nav>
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
