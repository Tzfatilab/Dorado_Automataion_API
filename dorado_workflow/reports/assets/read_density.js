/* Read density presentation. Source calls and exported samples are not recomputed. */
// Function: window.reportObservedMotifs.
// Inputs: data (saved read tracks, including analyzed sequence when exported).
// Outputs: The same track object with legacy search labels split into observed categories.
window.reportObservedMotifs = data => {
  if (!data || data.observedMotifLabels) return data;
  const sequence = data.sequence;
  const convert = groups => {
    if (!Array.isArray(groups)) return groups;
    const result = new Map();
    for (const group of groups) {
      // Current exports already distinguish searched and observed motifs.
      if (group.searched_motif) { result.set(JSON.stringify([group.label,group.role,group.searched_motif]),group); continue; }
      const motif = group.label.replace(' (canonical)', '');
      if (!/^[ACGTRYSWKMBDHVN]+$/.test(motif)) { result.set(group.label,group); continue; }
      for (const position of group.positions || []) {
        const [start,end] = position;
        const observed = typeof sequence === 'string' && start >= 0 && end <= sequence.length
          ? sequence.slice(start,end) : null;
        const label = !observed ? motif+' (searched motif; sequence unavailable)' :
          observed.length !== motif.length ? observed+' (partial match to '+motif+')' :
          observed !== motif ? 'Mismatch' : motif+(group.role === 'canonical'?' (canonical)':'');
        const key = JSON.stringify([label,group.role,motif]);
        if (!result.has(key)) result.set(key,{...group,label,searched_motif:motif,
          color:label==='Mismatch'?'#008060':label.endsWith(' (canonical)')?'#7C3AED':group.color,positions:[]});
        result.get(key).positions.push(position);
      }
    }
    return [...result.values()];
  };
  if (data.motifs_by_method) {
    for (const method of Object.keys(data.motifs_by_method)) data.motifs_by_method[method] = convert(data.motifs_by_method[method]);
    data.motifs = data.motifs_by_method.tvr_inclusive ?? data.motifs;
  } else data.motifs = convert(data.motifs);
  data.observedMotifLabels = true;
  return data;
};
// Shared local priority. Canonical/TSQ are protected; another exact TVR only
// competes with them by motif length inside a tandem array of >=2 copies.
window.motifDisplayPriority = motif => [
  motif.role==='canonical'&&motif.label.endsWith(' (canonical)')?3:
    motif.role==='tvr'&&motif.label==='TSQ'?2:motif.role==='tvr'?1:0,
  (motif.searched_motif || motif.label.match(/^[ACGT]+/)?.[0] || '').length,
  motif.repeat_tandem===true
];
window.compareMotifDisplayPriority = (a,b) => {
  const pa=window.motifDisplayPriority(a),pb=window.motifDisplayPriority(b);
  const band=p=>p[0]>=2||p[2]?2:p[0]>0?1:0;
  return band(pa)-band(pb) || pa[1]-pb[1] || pa[0]-pb[0];
};

window.selectWholeTvrMatches = (motifs, interval, sequence) => {
  if(!Array.isArray(motifs)||!interval)return motifs;
  const [start,end]=interval;
  if(!(end>start))return motifs;
  const starts=new Map();
  const expected=motif=>motif.searched_motif||motif.label;
  const complete=(motif,a,b)=>/^[ACGTRYSWKMBDHVN]+$/.test(expected(motif))
    &&(motif.label===expected(motif)||motif.label==='TSQ')
    &&a>=start&&b<=end&&b-a===expected(motif).length
    &&(typeof sequence!=='string'||sequence.slice(a,b)===expected(motif));
  for(const motif of motifs){
    if(motif.role!=='tvr'||motif.label==='TSQ')continue;
    const key=expected(motif);if(!starts.has(key))starts.set(key,new Set());
    for(const [a,b] of motif.positions||[])if(complete(motif,a,b))starts.get(key).add(a);
  }
  // Split local arrays from isolated occurrences of the SAME motif. A tandem
  // elsewhere in the read must not give an isolated occurrence extra priority.
  const prepared=motifs.flatMap(motif=>{
    if(motif.role!=='tvr')return [{...motif,repeat_tandem:false,repeat_tandem_interval:[start,end]}];
    const buckets=[[],[]],size=expected(motif).length,positions=starts.get(expected(motif));
    for(const [a,b] of motif.positions||[]){
      if(!complete(motif,a,b))continue;
      const cached=motif.repeat_tandem_interval?.[0]===start&&motif.repeat_tandem_interval?.[1]===end;
      const tandem=motif.label!=='TSQ'&&(cached&&motif.repeat_tandem===true||positions?.has(a-size)||positions?.has(a+size));
      buckets[tandem?1:0].push([a,b]);
    }
    return buckets.flatMap((positions,index)=>positions.length?[{...motif,positions,repeat_tandem:index===1,repeat_tandem_interval:[start,end]}]:[]);
  });
  const blocked=new Uint8Array(end-start),selected=new Map();
  const ordered=prepared.map((motif,index)=>({motif,index}))
    .sort((a,b)=>window.compareMotifDisplayPriority(b.motif,a.motif));
  for(let first=0;first<ordered.length;){
    let last=first+1;
    while(last<ordered.length&&window.compareMotifDisplayPriority(ordered[first].motif,ordered[last].motif)===0)last++;
    const coverage=[];
    for(let i=first;i<last;i++){
      const {motif,index}=ordered[i];
      const positions=(motif.positions||[]).filter(([a,b])=>motif.role!=='tvr'||!blocked.subarray(a-start,b-start).includes(1));
      selected.set(index,{...motif,positions});
      if(window.motifDisplayPriority(motif)[0]>0)for(const position of positions)coverage.push(position);
    }
    coverage.forEach(([a,b])=>{const lo=Math.max(start,a),hi=Math.min(end,b);if(hi>lo)blocked.fill(1,lo-start,hi-start);});
    first=last;
  }
  return prepared.map((_,index)=>selected.get(index));
};

// Function: window.readMappingSummary.
// Inputs: read (embedded read record); data (source/presentation data)
// Outputs: Validated query spans and human-readable mapping-summary text.
window.readMappingSummary = (read, data) => {
  // Function: escape.
  // Inputs: value (value to inspect or format)
  // Outputs: Escaped text safe for insertion into HTML.
  const escape = value => String(value).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
  const alignments = (data.alignments || []).filter(a => a.reference && a.reference !== '*');
  const descriptions = alignments.map(a => {
    const interval = a.normalized || a.raw;
    const start = a.normalized ? a.normalized.start + 1 : interval?.start;
    const end = interval?.end;
    const coordinates = start != null && end != null
      ? ' | reference: ' + escape(start) + '–' + escape(end) + ' bp' : '';
    return escape(a.display_reference || a.reference) + coordinates + (a.strand ? ' | strand: ' + escape(a.strand) : '');
  });
  const spans = alignments.filter(a => {
    const q = a.query_interval;
    return q?.space === 'nanotel_analyzed_read' && q.convention === 'zero_based_half_open' &&
      Number.isInteger(q.start) && Number.isInteger(q.end) && q.start >= 0 && q.end > q.start && q.end <= read.length;
  });
  const assigned = descriptions.length ? descriptions.join('<br>') :
    (read.chromosomes || []).length ? 'Assigned: ' + read.chromosomes.map(escape).join(', ') : 'No chromosome assignment exported';
  const reasons = [...new Set(alignments.map(a=>a.query_interval_reason).filter(Boolean))];
  const missingSpan = reasons.length ? 'Aligned span unavailable: '+reasons.map(escape).join('; ') : 'Aligned span within read not exported';
  return {spans, text: assigned + (spans.length ? '' : '<br>'+missingSpan)};
};

// Function: window.renderReadTracks.
// Inputs: parent (parent element); read (embedded read record); options (recorded track-display
// options)
// Outputs: Renders saved density, interval, mapping and sequence tracks in the parent.
window.renderReadTracks = (parent, read, options = {}) => {
  options = {...read.reportTrackOptions, ...options};
  // Function: add.
  // Inputs: tag (HTML tag name); text (displayed text); target (destination element or navigation
  // target)
  // Outputs: Created DOM element, appended to its target.
  const add = (tag, text, target) => {
    const element = document.createElement(tag);
    element.textContent = text;
    target.appendChild(element);
    return element;
  };
  const saved = document.getElementById('read-tracks-' + read.id);
  let data = read.track_data;
  if (!data && saved) {
    try { data = JSON.parse(saved.textContent); } catch (_) { data = null; }
  }
  data = window.reportObservedMotifs(data);
  const panel = add('section', '', parent);
  panel.className = 'read-density-panel';
  add('h3', 'Telomeric repeat density', panel);
  if (!data || !read.length || !window.Plotly) {
    add('p', 'Detailed read tracks are unavailable.', panel).className = 'note';
    return;
  }
  const chart = add('div', '', panel);
  chart.reportInteractiveRead={...read,track_data:data,reportTrackOptions:options};
  chart.className = 'read-density-chart';
  const traces = [], shapes = [], annotations = [];
  const extent = read.length / 1000;
  const exact = data.intervals.exact;
  const mismatch = options.mismatchEnabled === true ? data.intervals.mismatch : null;
  const inclusive = options.tvrEnabled === false ? null : data.intervals.tvr_inclusive;
  // Configured motifs with no exported hits do not belong in this read's legend.
  const motifMethod = options.tvrEnabled === false
    ? (options.mismatchEnabled === true ? 'mismatch' : options.mismatchEnabled === false ? 'exact' : null)
    : 'tvr_inclusive';
  const sourceMotifs = data.motifs_by_method
    ? data.motifs_by_method[motifMethod] ?? null : data.motifs;
  const selectedMotifs=window.selectWholeTvrMatches(sourceMotifs,data.intervals[motifMethod],data.sequence);
  // Paint the preferred motif last, using the same priority as composition.
  const motifs = (selectedMotifs || []).filter(m => Array.isArray(m.positions) && m.positions.length > 0).sort((a, b) =>
    window.compareMotifDisplayPriority(a,b) || a.label.localeCompare(b.label));
  // Legend order follows base percentages, independently of painting priority.
  const composition=window.readRepeatSummary?.({...data,motifs:selectedMotifs,
    intervals:{tvr_inclusive:data.intervals[motifMethod]}})?.composition||[];
  const motifBases=new Map(composition.map(item=>[item.label,item.bases]));
  const motifLegendRanks=new Map([...new Set([...motifs.map(m=>m.label),'Unassigned bases'])]
    .sort((a,b)=>(motifBases.get(b)||0)-(motifBases.get(a)||0)||a.localeCompare(b))
    .map((label,index)=>[label,index]));
  const canonicalName = [...new Set(motifs.filter(m => m.role === 'canonical')
    .map(m => m.searched_motif || m.label.replace(' (canonical)', '')))].join(', ');

  // Area layers retain the original exact, mismatch and TVR-inclusive series.
  // TVR-inclusive density is not a TVR-only density: overlaps forbid subtraction.
  const series = [
    ...(options.tsqEnabled ? [
      ...(options.ordinaryTvrEnabled ? [['tvr_only','Density + TVRs','#D5B800','rgba(213,184,0,0.10)']] : []),
      ['tsq_inclusive','Density + TSQ','#005566','rgba(0,85,102,0.08)']
    ] : [['tvr_inclusive', 'Density + TVR', '#D5B800', 'rgba(213,184,0,0.10)']]),
    ...(options.tsqEnabled && options.ordinaryTvrEnabled && !data.density?.tsq_inclusive ? [['tvr_inclusive','Density + TVRs + TSQ (legacy combined)','#005566',null]] : []),
    ['exact', 'Telomere density' + (canonicalName ? ' (' + canonicalName + ')' : ''), '#3979CC', 'rgba(57,121,204,0.08)'],
    ['mismatch', 'Density with mismatches', '#E87524', null]
  ];
  series.forEach(([method, name, color, fill]) => {
    // NanoTel can export exact values under the mismatch name when disabled.
    // Require explicit run-setting evidence, including for the legend entry.
    if (method === 'mismatch' && options.mismatchEnabled !== true) return;
    if (method === 'tvr_inclusive' && options.tvrEnabled === false) return;
    const samples = (data.density || {})[method];
    if (!samples || !samples.length) return;
    const x = samples.map(s => (s[0] + 1) / 1000), y = samples.map(s => s[2]);
    // NanoTel extends the last observed density to the end of the read.
    if (x[x.length - 1] < extent) { x.push(extent); y.push(y[y.length - 1]); }
    traces.push({type: 'scatter', mode: 'lines', name, x, y,
      line: {color, width: method === 'exact' ? 2.2 : 1.8,
        dash: 'solid'},
      fill: fill ? 'tozeroy' : 'none', fillcolor: fill || undefined,
      visible: true,
      hovertemplate: 'Position: %{x:.3f} kb<br>Density: %{y:.3f}<extra>%{fullData.name}</extra>'});
  });
  // Function: shade.
  // Inputs: start (interval start in the current coordinate space); end (interval end); color
  // (display color)
  // Outputs: Appends a shaded interval to the figure's shape collection.
  const shade = (start, end, color) => {
    if (end > start) shapes.push({type: 'rect', xref: 'x', yref: 'y',
      x0: start / 1000, x1: end / 1000, y0: 0, y1: 1, layer: 'below',
      line: {width: 0}, fillcolor: color});
  };
  if (exact) shade(exact[0], exact[1], 'rgba(124,58,237,0.06)');
  // Function: intervalStrip.
  // Inputs: intervals (exported coordinate intervals); name (trace/column name); color (display
  // color)
  // Outputs: Appends exported intervals as a plot trace.
  const intervalStrip = (intervals, name, color) => {
    const x=[], y=[];
    intervals.forEach(([start,end])=>{
      if(end>start){x.push(start/1000,end/1000,null);y.push(-.015,-.015,null);}
    });
    if(x.length) traces.push({type:'scatter',mode:'lines',name,x,y,
      line:{color,width:5},hovertemplate:'%{fullData.name}<br>%{x:.3f} kb<extra></extra>'});
  };
  if (exact) intervalStrip([exact], 'Telomere (canonical)', '#7C3AED');
  if (mismatch) {
    const extensions=[];
    if (!exact) extensions.push(mismatch);
    else {
      if(mismatch[0]<exact[0]) extensions.push([mismatch[0],Math.min(exact[0],mismatch[1])]);
      if(mismatch[1]>exact[1]) extensions.push([Math.max(exact[1],mismatch[0]),mismatch[1]]);
    }
    extensions.forEach(([start,end])=>shade(start,end,'rgba(0,128,96,0.09)'));
    intervalStrip(extensions,'Mismatch extension','#008060');
  }
  if (inclusive && exact) {
    shade(inclusive[0], Math.min(exact[0], inclusive[1]), 'rgba(213,184,0,0.12)');
    shade(Math.max(exact[1], inclusive[0]), inclusive[1], 'rgba(213,184,0,0.12)');
  }
  // NanoTel labels sequence outside the called interval as sub-telomere.
  // This is a source-call context, not a genomic mapping inference.
  const called = inclusive || mismatch || exact;
  if (called) {
    const x = [], y = [];
    [[0, called[0]], [called[1], read.length]].forEach(([start, end]) => {
      if (end > start) { x.push(start / 1000, end / 1000, null); y.push(0, 0, null); }
    });
    traces.push({type: 'scatter', mode: 'lines', name: 'Sub-telomere (NanoTel)', x, y,
      line: {color: '#000000', width: 4}, hovertemplate: 'Outside called telomere<br>%{x:.3f} kb<extra></extra>'});
    shapes.push({type: 'line', xref: 'x', yref: 'y', x0: called[1] / 1000,
      x1: called[1] / 1000, y0: 0, y1: 1.05, line: {color: '#243750', width: 1.5, dash: 'dash'}});
    annotations.push({xref: 'x', yref: 'y', x: called[1] / 1000, y: 1.06,
      text: 'Telomere end' + (inclusive ? (options.tsqEnabled ? (options.ordinaryTvrEnabled ? ' (including TVRs and TSQ)' : ' (including TSQ)') : ' (including TVRs)') : mismatch ? ' (1 mismatch)' : ' (canonical)') + '<br>' + (called[1] / 1000).toFixed(3) + ' kb',
      showarrow: false, xanchor: called[1] > read.length * 0.75 ? 'right' : 'left',
      xshift: called[1] > read.length * 0.75 ? -8 : 8, yanchor: 'bottom', font: {size: 12, color: '#243750'}});
    if (exact && called !== exact && exact[1] !== called[1]) {
      // A trace gives this boundary a visible legend key and hover explanation.
      const canonicalEnd=exact[1]/1000;
      traces.push({type:'scatter',mode:'lines',x:[canonicalEnd,canonicalEnd],y:[0,1],
        name:'Canonical telomere end (no mismatches)<br>'+canonicalEnd.toFixed(3)+' kb',
        legendgroup:'canonical-boundary',legendrank:-1,
        line:{color:'#7C3AED',width:1,dash:'dot'},
        hovertemplate:'Canonical telomere end (no mismatches)<br>'+canonicalEnd.toFixed(3)+' kb<extra></extra>'});
    }
  }

  // Compact shared lanes match the reference layout. Canonical intervals are
  // drawn first; overlapping variants remain available through legend toggles.
  // Function: intervalTrace.
  // Inputs: motif (motif record); positions (positions); lane (lane); showlegend (showlegend)
  // Outputs: Plotly horizontal-bar trace describing the exported motif intervals.
  function intervalTrace(motif, positions, lane, showlegend) {
    return {type: 'bar', orientation: 'h', xaxis: 'x2', yaxis: 'y2',
      name: motif.label, legendgroup: motif.label, legend: 'legend2', showlegend,
      legendrank: motifLegendRanks.get(motif.label)??1000,
      base: positions.map(p => p[0] / 1000), x: positions.map(p => (p[1] - p[0]) / 1000),
      y: positions.map(() => lane), width: 0.56,
      marker: {color: motif.color, line: {width: 0}},
      customdata: positions.map(p => [p[0] + 1, p[1]]),
      hovertemplate: '%{fullData.name}<br>%{customdata[0]:,}–%{customdata[1]:,} bp<extra></extra>'};
  }
  // Unassigned means no exported motif hit within the TVR-inclusive interval,
  // using the same retained matches and denominator as the composition chart.
  if (inclusive && Array.isArray(selectedMotifs)) {
    const spans=motifs.flatMap(m=>m.positions).map(([a,b])=>[Math.max(a,inclusive[0]),Math.min(b,inclusive[1])])
      .filter(([a,b])=>b>a).sort((a,b)=>a[0]-b[0]||a[1]-b[1]);
    const gaps=[];let cursor=inclusive[0];
    spans.forEach(([a,b])=>{if(a>cursor)gaps.push([cursor,a]);cursor=Math.max(cursor,b);});
    if(cursor<inclusive[1])gaps.push([cursor,inclusive[1]]);
    if(gaps.length)traces.push(intervalTrace({label:'Unassigned bases',color:'#b5bdc7'},gaps,2,true));
  }
  const shownMotifLabels = new Set();
  motifs.forEach(m => {
    traces.push(intervalTrace(m, m.positions, 2, !shownMotifLabels.has(m.label)));
    shownMotifLabels.add(m.label);
  });
  const mapping = window.readMappingSummary(read, data);
  // Keep all source alignments, sharing a lane only for the same reference
  // (including its Head/Tail arm). Strand and MAPQ remain per-span metadata.
  const mappingGroups = new Map();
  mapping.spans.forEach(alignment => {
    const key = String(alignment.reference);
    if (!mappingGroups.has(key)) mappingGroups.set(key, []);
    mappingGroups.get(key).push(alignment);
  });
  const mappingRows = Math.max(1, mappingGroups.size);
  const mappingStep = 1.8;
  const mappingTop = -.6;
  [[2, 'Motif type'], [1, 'Sequence'], [mappingTop-(mappingRows-1)*mappingStep/2, 'Mapping<br>to genome']].forEach(([y, text]) =>
    annotations.push({xref: 'paper', yref: 'y2', x: 0, y, text, showarrow: false,
      xanchor: 'right', xshift: -12, font: {size: 12, color: '#243750'}}));
  const mappingPixels = Math.max(100, parent.clientWidth - (parent.clientWidth < 850 ? 155 : 400));
  [...mappingGroups.values()].forEach((alignments,index) => {
    const alignment = alignments[0];
    const reference = String(alignment.display_reference || alignment.reference).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
    const y = mappingTop-index*mappingStep;
    traces.push({type:'scatter',mode:'lines',xaxis:'x2',yaxis:'y2',
      x:[0,extent,extent,0,0],y:[y-.28,y-.28,y+.28,y+.28,y-.28],
      fill:'toself',fillcolor:'#e0e5ed',line:{width:0},showlegend:false,
      hoverinfo:'skip',name:'Outside mapped region'});
    const strands = [...new Set(alignments.map(a => a.query_strand).filter(s => s === '+' || s === '-'))];
    const qualities = alignments.map(a => a.mapq).filter(q => Number.isFinite(q) && q >= 0 && q < 255);
    const minQuality = Math.min(...qualities), maxQuality = Math.max(...qualities);
    const groupMapq = qualities.length ? ' | MAPQ '+minQuality+(maxQuality !== minQuality ? '\u2013'+maxQuality : '') : '';
    const label = reference + (strands.length === 1
      ? ' | strand '+(strands[0] === '-' ? '\u2212 \u2190' : '+ \u2192')
      : strands.length > 1 ? ' | strands + / \u2212' : '') + groupMapq;
    annotations.push({xref:'paper',yref:'y2',x:0,y:y+.42,xanchor:'left',yanchor:'bottom',
      text:label,showarrow:false,font:{size:12,color:'#243750'}});
    alignments.forEach(alignment => {
    const q = alignment.query_interval;
    const start = q.start / 1000, end = q.end / 1000;
    const strand = alignment.query_strand;
    const mapq = Number.isFinite(alignment.mapq) && alignment.mapq >= 0 && alignment.mapq < 255
      ? ' | MAPQ '+alignment.mapq : '';
    const hover = reference+'<br>Within read: '+(q.start+1).toLocaleString()+'\u2013'+q.end.toLocaleString()+' bp'+
      (strand ? '<br>Strand: '+strand : '')+mapq;
    traces.push({type:'scatter', mode:'lines', xaxis:'x2', yaxis:'y2',
      x:[start,end,end,start,start], y:[y-.28,y-.28,y+.28,y+.28,y-.28],
      fill:'toself', fillcolor:'#276bd1',line:{color:'#276bd1',width:0},
      hoveron:'fills',hovertemplate:hover+'<extra></extra>',showlegend:false,name:'Aligned read span'});
    // Nearby spans share a lane; their precise coordinates stay in hover
    // rather than stacking overlapping coordinate labels below the row.
    if (alignments.length > 1) return;
    const availablePixels=(end-start)/extent*mappingPixels;
    // Function: coordinateLabel.
    // Inputs: position (coordinate-label position); anchor (text anchor)
    // Outputs: Appends a coordinate annotation and returns the resulting annotation count.
    const coordinateLabel=(position,anchor)=>annotations.push({xref:'x2',yref:'y2',
      x:position,y:y-.38,yanchor:'top',xanchor:anchor,
      text:position.toFixed(2)+' kb',showarrow:false,font:{size:11,color:'#243750'}});
    if (availablePixels > 120) { coordinateLabel(start,'left'); coordinateLabel(end,'right'); }
    else annotations.push({xref:'x2',yref:'y2',x:(start+end)/2,y:y-.38,yanchor:'top',
      xanchor:start > extent*.75 ? 'right' : start < extent*.25 ? 'left' : 'center',
      text:start.toFixed(2)+'\u2013'+end.toFixed(2)+' kb',showarrow:false,font:{size:11,color:'#243750'}});
    });
  });
  if (!mapping.spans.length) annotations.push({xref: 'x2', yref: 'y2', x: extent / 2, y: 0, text: mapping.text,
    showarrow: false, font: {size: 12, color: '#738292'}});
  if (!(data.density || {}).exact?.length && !(data.density || {}).tvr_inclusive?.length) {
    annotations.push({xref: 'paper', yref: 'y', x: 0.5, y: 0.5,
      text: 'Density samples unavailable', showarrow: false});
  }
  if (!motifs.length) annotations.push({xref: 'x2', yref: 'y2', x: extent / 2, y: 2,
    text: selectedMotifs == null ? 'Motif positions unavailable' : 'No exported motif matches', showarrow: false});
  const narrow = parent.clientWidth < 850;
  const bottomMargin = narrow ? 220 : 60;
  const tracksHeight = 125 + mappingRows*64;
  const densityHeight = narrow ? 360 : 300;
  const plotHeight = tracksHeight + 45 + densityHeight;
  const topMargin = 24;
  const height = topMargin + bottomMargin + plotHeight;
  // Plotly's inner container uses height:100%; give it a definite parent height
  // to prevent a large empty area beneath the SVG in the reusable read shell.
  chart.style.height = height + 'px';
  const sequence = typeof data.sequence === 'string' && data.sequence.length === read.length ? data.sequence : null;
  if (!sequence) annotations.push({xref:'x2', yref:'y2', x:extent/2, y:1,
    text:'Sequence unavailable (matching analyzed FASTA required)', showarrow:false,
    font:{size:12,color:'#738292'}});
  // Function: updateSelection.
  // Inputs: None; uses the current report/browser state.
  // Outputs: Updates the sequence controls for the current selected interval.
  let updateSelection = () => {};
  if (sequence) {
    const controls=add('div','',panel);controls.className='read-sequence-controls';
    const scopeLabel=add('label','Sequence: ',controls),scope=add('select','',scopeLabel);
    [['whole','Whole read'],['region','Selected region']].forEach(([value,label])=>{const option=add('option',label,scope);option.value=value;});
    const startLabel=add('label','Start (bp) ',controls),startInput=add('input','',startLabel);
    const endLabel=add('label','End (bp) ',controls),endInput=add('input','',endLabel);
    [startInput,endInput].forEach(input=>{input.type='number';input.min=1;input.max=sequence.length;input.step=1;});
    startInput.value=1;endInput.value=sequence.length;
    const zoomButton=add('button','Zoom to region',controls);zoomButton.type='button';
    const copy=add('button','Copy sequence',controls);copy.type='button';
    const download=add('button','Download FASTA',controls);download.type='button';
    const message=add('span','',controls);message.setAttribute('role','status');
    // Function: selection.
    // Inputs: None; uses the current report/browser state.
    // Outputs: Validated 1-based start/end and selected sequence text, or null for invalid bounds.
    const selection=()=>{
      const start=scope.value==='whole'?1:Number(startInput.value),end=scope.value==='whole'?sequence.length:Number(endInput.value);
      if (!Number.isInteger(start)||!Number.isInteger(end)||start<1||end<start||end>sequence.length) {
        message.textContent='Enter valid 1-based coordinates within this read.';return null;
      }
      return {start,end,text:sequence.slice(start-1,end)};
    };
    [startInput,endInput].forEach(input=>input.addEventListener('input',()=>{scope.value='region';message.textContent='';}));
    // Function: scope.onchange.
    // Inputs: None; uses the current report/browser state.
    // Outputs: Handles the UI action and updates the associated report controls.
    scope.onchange=()=>{message.textContent='';};
    // Function: zoomButton.onclick.
    // Inputs: None; uses the current report/browser state.
    // Outputs: Handles the UI action and updates the associated report controls.
    zoomButton.onclick=()=>{scope.value='region';const selected=selection();if(selected&&chart._fullLayout)Plotly.relayout(chart,{'xaxis2.range':[(selected.start-1)/1000,selected.end/1000]});};
    // Function: copy.onclick.
    // Inputs: None; uses the current report/browser state.
    // Outputs: Promise completing after the selected UI action finishes.
    copy.onclick=async()=>{
      const selected=selection();if(!selected)return;
      try {
        if (!navigator.clipboard?.writeText) throw new Error('Clipboard unavailable');
        await navigator.clipboard.writeText(selected.text);
        message.textContent='Copied '+selected.text.length.toLocaleString()+' bases ('+selected.start+' - '+selected.end+' bp).';
      } catch (_) {
        let manual=panel.querySelector('.read-sequence-copy');
        if(!manual){manual=add('textarea','',panel);manual.className='read-sequence-copy';manual.readOnly=true;manual.setAttribute('aria-label','Selected sequence for manual copying');}
        manual.value=selected.text;manual.focus();manual.select();
        message.textContent='Automatic copy unavailable. Press Ctrl+C to copy the selected sequence.';
      }
    };
    // Function: download.onclick.
    // Inputs: None; uses the current report/browser state.
    // Outputs: Handles the UI action and updates the associated report controls.
    download.onclick=()=>{
      const selected=selection();if(!selected)return;
      const header=(read.header||read.id).replace(/[\r\n]/g,' ')+' | '+read.label+' | analyzed_orientation | '+selected.start+'-'+selected.end+' bp';
      const wrapped=selected.text.match(/.{1,80}/g).join('\n');
      const url=URL.createObjectURL(new Blob(['>'+header+'\n'+wrapped+'\n'],{type:'text/plain'}));
      const link=add('a','',controls);link.href=url;
      link.download=(read.label||read.id).replace(/[^a-zA-Z0-9_-]/g,'_')+'_'+selected.start+'-'+selected.end+'.fasta';link.click();link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
      message.textContent='Downloaded '+selected.text.length.toLocaleString()+' bases.';
    };
    // Function: updateSelection.
    // Inputs: event (browser pointer/event object)
    // Outputs: Updates the sequence controls for the current selected interval.
    updateSelection=event=>{
      if(!event || !Object.keys(event).some(key=>/^xaxis2?\.(range|autorange)/.test(key)))return;
      const range=chart._fullLayout?.xaxis2?.range;if(!range)return;
      const lo=Math.min(...range),hi=Math.max(...range);
      startInput.value=Math.max(1,Math.min(sequence.length,Math.floor(lo*1000+1e-7)+1));
      endInput.value=Math.max(Number(startInput.value),Math.min(sequence.length,Math.ceil(hi*1000-1e-7)));
      scope.value=Number(startInput.value)===1&&Number(endInput.value)===sequence.length?'whole':'region';
      message.textContent='';
    };
  }
  Plotly.newPlot(chart, traces, {
    template: 'plotly_white', height, barmode: 'overlay',
    margin: {l: 130, r: narrow ? 25 : 270, t: topMargin, b: bottomMargin},
    font: {family: 'Segoe UI, Arial', color: '#14263c'},
    xaxis: {domain: [0, 1], range: [0, extent], anchor: 'y', showticklabels: false, matches: 'x2'},
    yaxis: {domain: [(tracksHeight+45)/plotHeight, 1], range: [-0.035, 1.18], title: {text: 'Density'}, dtick: 0.2},
    xaxis2: {domain: [0, 1], range: [0, extent], anchor: 'y2', title: {text: 'Position (kb)'}, zeroline: false},
    yaxis2: {domain: [0, tracksHeight/plotHeight], range: [mappingTop-(mappingRows-1)*mappingStep-1, 2.5], showticklabels: false, showgrid: false, zeroline: false, fixedrange: true},
    legend: narrow ? {orientation: 'h', x: 0, y: -0.18, font: {size: 11}} :
      {x: 1.02, y: 1, font: {size: 12}, bgcolor: 'rgba(255,255,255,0.9)'},
    // Keep motif colors next to the motif strip, separate from density curves.
    legend2: narrow ? {orientation: 'h', x: 0, y: -0.42, font: {size: 11}} :
      {x: 1.02, y: 0.24, yanchor: 'top', maxheight: 0.3,
        font: {size: 12}, bgcolor: 'rgba(255,255,255,0.9)'},
    shapes, annotations
  }, {responsive: true, displaylogo: false}).then(() => {
    if (!sequence) return;
    chart.on('plotly_relayout', updateSelection);
    // Canvas avoids creating thousands of DOM nodes or extra per-base JSON.
    // Both zoom and resize use Plotly's current shared position axis.
    const canvas = add('canvas', '', chart);
    canvas.className = 'read-sequence-canvas';
    canvas.setAttribute('aria-label', 'Analyzed read sequence; zoom in to see nucleotide letters');
    chart.style.position = 'relative';
    Object.assign(canvas.style, {position:'absolute', pointerEvents:'none', zIndex:'2'});
    const colors = {A:'#35a56f', C:'#387bd4', G:'#c89820', T:'#d85365'};
    // Function: paintSequence.
    // Inputs: target (destination element or navigation target); scale (canvas pixel scale); layout
    // (figure layout)
    // Outputs: Draws the sequence canvas and returns its export bounds, or no bounds when
    // unavailable.
    const paintSequence = (target, scale, layout = chart._fullLayout) => {
      if (!chart.isConnected || !chart._fullLayout) return;
      const x = layout.xaxis2, y = layout.yaxis2;
      const width = Math.max(1, Math.round(x._length)), height = 23;
      target.width = Math.ceil(width * scale); target.height = Math.ceil(height * scale);
      Object.assign(target.style, {left:x._offset+'px', top:(y._offset+y.l2p(1)-height/2)+'px',
        width:width+'px', height:height+'px'});
      const ctx = target.getContext('2d');ctx.scale(scale,scale);
      const lo = Math.max(0, Math.floor(Math.min(...x.range)*1000));
      const hi = Math.min(sequence.length, Math.ceil(Math.max(...x.range)*1000));
      const baseWidth = Math.abs(x.l2p(.001)-x.l2p(0));
      ctx.font = 'bold 14px monospace';ctx.textAlign='center';ctx.textBaseline='middle';
      for (let i=lo; i<hi; i++) {
        const left=x.l2p(i/1000), right=x.l2p((i+1)/1000);
        ctx.fillStyle=colors[sequence[i]] || '#929baa';
        ctx.fillRect(Math.min(left,right),0,Math.max(1,Math.abs(right-left)),height);
        if (baseWidth >= 10) {ctx.fillStyle='#fff';ctx.fillText(sequence[i],(left+right)/2,height/2);}
      }
      return {x:x._offset,y:y._offset+y.l2p(1)-height/2,width,height};
    };
    // Function: drawSequence.
    // Inputs: None; uses the current report/browser state.
    // Outputs: Redraws the sequence canvas and returns the available drawing bounds.
    const drawSequence = () => paintSequence(canvas, window.devicePixelRatio || 1);
    // Function: chart.reportExportOverlay.
    // Inputs: scale (canvas pixel scale); layout (figure layout)
    // Outputs: Overlay bounds and a PNG data URL for graph export, or null when unavailable.
    chart.reportExportOverlay = (scale, layout) => {
      const exported=document.createElement('canvas');
      const bounds=paintSequence(exported,scale,layout);
      return bounds ? {...bounds,href:exported.toDataURL('image/png')} : null;
    };
    chart.on('plotly_afterplot', drawSequence);
    chart.on('plotly_relayout', drawSequence);
    drawSequence();
  }).catch(() => {
    chart.textContent = 'The exported density graph could not be displayed.';
  });
  if (sequence) add('p', 'Sequence: analyzed NanoTel orientation. Zoom in to see A, C, G and T letters (green, blue, gold and red); ambiguous bases are gray.', panel).className = 'note';
  const boundaryNote=exact&&called!==exact&&exact[1]!==called[1]
    ? ' Purple dotted line: canonical telomere end without mismatches ('+(exact[1]/1000).toFixed(3)+' kb). Dark dashed line: end of the selected telomere call ('+(called[1]/1000).toFixed(3)+' kb), as labeled above.' : '';
  add('p', 'NanoTel-exported window densities and call boundaries; no new detection. Variant-inclusive density includes canonical matches plus the named variant category (TVRs or TSQ). Motif colors can overlap; toggle the legend to inspect them. Unmarked bases are not classified as genomic sequence.'+boundaryNote, panel).className = 'note';
};
