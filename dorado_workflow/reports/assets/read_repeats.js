/* Presentation aggregates of exported hits; no repeat search or new calling. */
// Function: window.readRepeatSummary.
// Inputs: data (source/presentation data)
// Outputs: Base composition and merged region summaries, or null without a usable interval.
window.readRepeatSummary = data => {
  data = window.reportObservedMotifs?.(data) || data;
  const interval = data?.intervals?.tvr_inclusive;
  if (!interval || !Array.isArray(data.motifs)) return null;
  const [start, end] = interval, groups = [], priorities = [], events = new Map();
  // Current reports carry the validated NanoTel composition. Coordinates below
  // serve the region table; base attribution is only a legacy-file fallback.
  const source=data.repeat_composition;
  const sourceComposition=source?.composition_policy==='canonical_tsq_tandem_tvr_v1'&&source?.start===start&&source?.end===end&&Array.isArray(source.entries)
    &&source.entries.every(item=>typeof item.label==='string'&&Number.isSafeInteger(item.bases)&&item.bases>=0)
    &&source.entries.reduce((sum,item)=>sum+item.bases,0)===end-start?source.entries:null;
  const selectedMotifs=window.selectWholeTvrMatches(data.motifs,interval,data.sequence);
  if (!(end > start)) return null;
  // Function: event.
  // Inputs: position (coordinate-label position); index (zero-based index); delta (change in active
  // match count)
  // Outputs: Registers an interval-edge event used by the motif-coverage sweep.
  const event = (position, index, delta) => {
    if (!events.has(position)) events.set(position, []);
    events.get(position).push([index, delta]);
  };
  const regions = [], unassignedRegions = [], sourcePositions = [];
  selectedMotifs.forEach(motif => {
    const positions = motif.positions.map(([a, b]) => ({
      start:Math.max(start,a),end:Math.min(end,b)
    })).filter(p=>p.end>p.start).sort((a,b)=>a.start-b.start||a.end-b.end);
    // Multiple searched motifs can contribute to the shared Mismatch category.
    // Treat their overlapping spans as one category, counting each base once.
    let index = groups.findIndex((group,index) => group.label === motif.label &&
      window.compareMotifDisplayPriority(motif,priorities[index])===0);
    if (index < 0) {
      index = groups.length; groups.push({label: motif.label, color: motif.color, bases: 0});
      priorities.push(motif);
    }
    if (!sourcePositions[index]) sourcePositions[index]=[];
    for(const position of positions)sourcePositions[index].push(position);
    positions.forEach(({start:a,end:b}) => {
      event(a, index, 1); event(b, index, -1);
    });
  });
  // Assign each base to the highest-priority active motif. Canonical/TVR
  // overlaps are resolved; equally long competing TVRs stay ambiguous.
  event(start, -1, 0); event(end, -1, 0);
  const active = new Map(); let previous = start, overlap = 0, unassigned = 0, variantOverlapOnly = true;
  [...events.keys()].sort((a, b) => a - b).forEach(position => {
    const width = position - previous;
    if (!active.size) {
      unassigned += width;
      if (width > 0) {
        const last=unassignedRegions[unassignedRegions.length-1];
        if(last && last.end===previous) last.end=position;
        else unassignedRegions.push({start:previous,end:position,matches:null,motif:'Unassigned bases',color:'#b5bdc7'});
      }
    }
    else if(!sourceComposition) {
      let winner=null,tied=false;
      active.forEach((count,index)=>{
        const comparison=winner===null?1:window.compareMotifDisplayPriority(priorities[index],priorities[winner]);
        if(comparison>0){winner=index;tied=false;}
        else if(comparison===0)tied=true;
      });
      const tier=window.motifDisplayPriority(priorities[winner])[0];
      if(tied&&tier<2){
        overlap+=width;variantOverlapOnly=variantOverlapOnly&&tier===1;
      } else {
        groups[winner].bases+=width;
      }
    }
    events.get(position).forEach(([index, delta]) => {
      if (index < 0) return;
      const count = (active.get(index) || 0) + delta;
      if (count) active.set(index, count); else active.delete(index);
    });
    previous = position;
  });
  // Table rows show complete retained source hits, never fragments from the
  // base partition. Equal-length alternatives can share the ambiguity slice.
  sourcePositions.forEach((positions,index)=>{
    if(priorities[index].role!=='tvr')return;
    let last=null;
    positions.sort((a,b)=>a.start-b.start||a.end-b.end).forEach(hit=>{
      if(last&&hit.start<=last.end){last.end=Math.max(last.end,hit.end);last.matches++;}
      else {last={start:hit.start,end:hit.end,matches:1,motif:groups[index].label,color:groups[index].color};regions.push(last);}
    });
  });
  if (overlap) groups.push({label: variantOverlapOnly ? 'Overlapping TVRs (equal length)' : 'Overlapping motifs (equal priority)', color: '#5F6875', bases: overlap});
  if (unassigned) groups.push({label: 'Unassigned bases', color: '#b5bdc7', bases: unassigned});
  regions.sort((a, b) => a.start - b.start || a.end - b.end || a.motif.localeCompare(b.motif));
  const combined=new Map();
  for(const group of groups){
    if(!combined.has(group.label))combined.set(group.label,{...group,bases:0});
    combined.get(group.label).bases+=group.bases;
  }
  return {start, end, regions, unassignedRegions, composition: sourceComposition || [...combined.values()].filter(g => g.bases > 0).sort((a,b)=>b.bases-a.bases||a.label.localeCompare(b.label))};
};

// Function: window.renderReadRepeats.
// Inputs: parent (parent element); read (embedded read record)
// Outputs: Renders the composition and region table from saved repeat data.
window.renderReadRepeats = (parent, read) => {
  // Function: add.
  // Inputs: tag (HTML tag name); text (displayed text); target (destination element or navigation
  // target)
  // Outputs: Created DOM element, appended to its target.
  const add = (tag, text, target) => {const e = document.createElement(tag); e.textContent = text; target.appendChild(e); return e;};
  let data = read.track_data;
  if (!data) {
    try { data = JSON.parse(document.getElementById('read-tracks-' + read.id)?.textContent || 'null'); } catch (_) {}
  }
  const summary = window.readRepeatSummary(data);
  if (!summary) return null;  // Missing evidence: omit both panels entirely.
  const grid = add('div', '', parent); grid.className = 'read-repeat-panels';
  const detected = add('section', '', grid), composition = add('section', '', grid);
  const hasTsq=summary.regions.some(region=>region.motif.startsWith('TSQ'));
  const regionsTitle=hasTsq?'TVRs, TSQ and unassigned regions':'TVRs and unassigned regions';
  const regionsHeading=add('h3',regionsTitle,detected);
  add('h3', 'Repeat composition in telomere region', composition);
  const span = summary.end - summary.start;
  const shortUnassigned=summary.unassignedRegions.filter(region=>region.end-region.start<4);
  const hiddenBases=shortUnassigned.reduce((total,region)=>total+region.end-region.start,0);
  let showAllUnassigned=false;
  const gapNote=add('p','',detected);gapNote.className='note read-short-gap-note';gapNote.setAttribute('role','status');
  const gapToggle=shortUnassigned.length?add('button','Show all',detected):null;
  if(gapToggle){gapToggle.type='button';gapToggle.className='read-short-gap-toggle';gapToggle.setAttribute('aria-label','Show all unassigned regions, including gaps shorter than 4 bp');}
  // Group by motif, retaining genomic order within each motif and stable region
  // numbers across pages. Only presentation order changes, never source values.
  const byMotif = new Map();
  [...summary.regions,...summary.unassignedRegions].forEach(region => {
    if (!byMotif.has(region.motif)) byMotif.set(region.motif, []);
    byMotif.get(region.motif).push(region);
  });
  const tableRegions = [...byMotif.values()].flatMap(regions =>
    regions.map((region, index) => ({...region, number: index + 1})));
  const filter=add('details','',detected);filter.className='read-motif-filter';
  const filterTitle=add('summary','Filter motifs / categories',filter);
  const selectedMotifs=new Set(byMotif.keys());
  const filterActions=add('div','',filter),filterValues=add('div','',filter);
  const filterBoxes=[];
  // Function: updateFilter.
  // Inputs: None; uses the current report/browser state.
  // Outputs: Applies the selected motif categories to the region table.
  const updateFilter=()=>{
    filterTitle.textContent='Filter motifs / categories ('+selectedMotifs.size+' of '+byMotif.size+')';
    page=0;render();
  };
  [['Select all',true],['Clear',false]].forEach(([label,checked])=>{
    const button=add('button',label,filterActions);button.type='button';
    // Function: button.onclick.
    // Inputs: None; uses the current report/browser state.
    // Outputs: Handles the UI action and updates the associated report controls.
    button.onclick=()=>{filterBoxes.forEach(([motif,box])=>{box.checked=checked;checked?selectedMotifs.add(motif):selectedMotifs.delete(motif);});updateFilter();};
  });
  byMotif.forEach((regions,motif)=>{
    const label=add('label','',filterValues),box=add('input','',label);box.type='checkbox';box.checked=true;
    add('span',motif+' ('+regions.length+')',label);filterBoxes.push([motif,box]);
    // Function: box.onchange.
    // Inputs: None; uses the current report/browser state.
    // Outputs: Handles the UI action and updates the associated report controls.
    box.onchange=()=>{box.checked?selectedMotifs.add(motif):selectedMotifs.delete(motif);updateFilter();};
  });
  const scroll = add('div', '', detected); scroll.className = 'reads-scroll';
  const table = add('table', '', scroll); table.className = 'reads-table read-tvr-table';
  const heading = add('tr', '', add('thead', '', table));
  const columns=[['Motif / category','motif'],['Region','number'],['Start (bp)','start'],['End (bp)','end'],['Region length (bp)','length'],['Repeats (matches)','matches'],['Relative position','start']];
  let sortKey=null,ascending=true;
  columns.forEach(([label,key])=>{
    const th=add('th','',heading),button=add('button',label+' \u2195',th);button.type='button';button.className='read-column-filter';
    button.title='Sort '+label;
    // Function: button.onclick.
    // Inputs: None; uses the current report/browser state.
    // Outputs: Handles the UI action and updates the associated report controls.
    button.onclick=()=>{ascending=sortKey===key?!ascending:true;sortKey=key;page=0;render();};
    th.dataset.sortKey=key;
  });
  const body = add('tbody', '', table), nav = add('nav', '', detected); nav.className = 'read-pagination';
  nav.setAttribute('aria-label', 'Detected TVR regions');
  let page = 0;
  // Function: render.
  // Inputs: None; uses the current report/browser state.
  // Outputs: Rebuilds the visible table/page using the current filters, sort and pagination.
  const render = () => {
    body.replaceChildren(); nav.replaceChildren();
    const shownCount=summary.unassignedRegions.length-(showAllUnassigned?0:shortUnassigned.length);
    regionsHeading.textContent=regionsTitle+' ('+summary.regions.length.toLocaleString()+(hasTsq?' TVR/TSQ regions, ':' TVR regions, ')+shownCount.toLocaleString()+' unassigned shown)';
    gapNote.textContent=showAllUnassigned?'All unassigned regions are listed. Base composition and percentages include every base.':
      shortUnassigned.length?shortUnassigned.length.toLocaleString()+' short unassigned regions (1\u20133 bp), totaling '+hiddenBases.toLocaleString()+' bp, are hidden. Base composition and percentages include these bases.':
      'No unassigned regions shorter than 4 bp. All unassigned regions are listed.';
    if(gapToggle){gapToggle.textContent=showAllUnassigned?'Show 4 bp and above':'Show all';gapToggle.setAttribute('aria-pressed',String(showAllUnassigned));}
    const sorted=tableRegions.filter(region=>selectedMotifs.has(region.motif)
      &&(showAllUnassigned||region.motif!=='Unassigned bases'||region.end-region.start>=4));
    if(sortKey) sorted.sort((a,b)=>{
      // Function: value.
      // Inputs: r (r)
      // Outputs: Selected measurement or table value for the current row.
      const value=r=>sortKey==='length'?r.end-r.start:r[sortKey];
      const av=value(a),bv=value(b);
      if(av==null||bv==null)return av==null&&bv==null?0:av==null?1:-1;
      const comparison=typeof av==='number'?av-bv:String(av).localeCompare(String(bv),undefined,{numeric:true});
      return (ascending?1:-1)*comparison;
    });
    heading.querySelectorAll('th').forEach(th=>th.setAttribute('aria-sort',th.dataset.sortKey===sortKey?(ascending?'ascending':'descending'):'none'));
    // Function: table.reportExportData.
    // Inputs: None; uses the current report/browser state.
    // Outputs: Headers and current filtered/sorted table rows for export.
    table.reportExportData=()=>({name:'TVR and unassigned regions',
      headers:columns.map(([label],index)=>index===6?label+' (%)':label),
      rows:sorted.map(region=>[region.motif,'Region '+region.number,region.start+1,region.end,
        region.end-region.start,region.matches??'Not applicable',100*(region.start-summary.start)/span])});
    if(!sorted.length){const row=add('tr','',body);add('td','No regions match the selected motifs / categories.',row).colSpan=columns.length;}
    const visible = sorted.slice(page * 25, (page + 1) * 25);
    visible.forEach((region, i) => {
      const row = add('tr', '', body);
      // A motif appears once for its visible group, including on continuation
      // pages. Limit rowspan to this page so the table remains well formed.
      if (i === 0 || visible[i - 1].motif !== region.motif) {
        const motif = add('td', region.motif, row);
        let groupEnd=i+1;
        while(groupEnd<visible.length && visible[groupEnd].motif===region.motif)groupEnd++;
        motif.rowSpan=groupEnd-i;
        motif.style.color = region.color; motif.style.fontWeight = '600'; motif.style.verticalAlign = 'middle';
      }
      const regionCell=add('td','',row);
      const zoom=add('button','Region '+region.number,regionCell);zoom.type='button';zoom.className='read-region-zoom';
      zoom.title='Zoom to '+(region.start+1).toLocaleString()+' - '+region.end.toLocaleString()+' bp';
      // Function: zoom.onclick.
      // Inputs: None; uses the current report/browser state.
      // Outputs: Handles the UI action and updates the associated report controls.
      zoom.onclick=()=>{
        const chart=parent.querySelector('.read-density-chart');
        if (chart?._fullLayout) {
          Plotly.relayout(chart, {'xaxis2.range':[region.start/1000,region.end/1000]});
          chart.scrollIntoView({behavior:'smooth',block:'center'});
        }
      };
      [region.start + 1, region.end, region.end - region.start].forEach(value => add('td', value.toLocaleString(), row));
      add('td', region.matches==null?'Not applicable':region.matches.toLocaleString(), row);
      add('td', (100 * (region.start - summary.start) / span).toFixed(1) + '%', row);
    });
    if (sorted.length > 25) {
      [['Previous', -1, page === 0], ['Next', 1, (page + 1) * 25 >= sorted.length]].forEach(([label, change, disabled]) => {
        const button = add('button', label, nav); button.type = 'button'; button.disabled = disabled;
        // Function: button.onclick.
        // Inputs: None; uses the current report/browser state.
        // Outputs: Handles the UI action and updates the associated report controls.
        button.onclick = () => {page += change; render();};
      });
    }
  };
  if(gapToggle)gapToggle.onclick=()=>{showAllUnassigned=!showAllUnassigned;page=0;render();};
  render();
  if (!summary.regions.length) add('p', 'No TVR regions remain after applying motif-length priority.', detected);
  add('p', 'Regions use the same priority as the composition chart: canonical and TSQ first; only a longer TVR in at least two consecutive copies can override them. Only complete exact TVR matches are listed. A TVR overlapping a higher-priority match is rejected in full. Adjacent or overlapping retained matches of the same motif form one row. Equal-length alternatives remain ambiguous; their shared bases are counted once in composition. Repeats counts complete retained matches. Positions are 1-based inclusive; relative position is the row start within the telomere interval. Unassigned regions have no retained motif match.', detected).className = 'note';

  const layout = add('div', '', composition); layout.className = 'read-composition-layout';
  const plot = add('div', '', layout); plot.className = 'read-composition-donut'; plot.style.height = '270px';
  const legend = add('ul', '', layout); legend.className = 'read-composition-legend';
  summary.composition.forEach(item => {
    const entry = add('li', '', legend), swatch = add('span', '', entry);
    swatch.className = 'motif-swatch'; swatch.style.backgroundColor = item.color;
    add('span', item.label, entry);
    add('strong', (item.bases > 0 && 100 * item.bases / span < .1 ? '<0.1%' : (100 * item.bases / span).toFixed(1) + '%'), entry);
  });
  if (window.Plotly) Plotly.newPlot(plot, [{type: 'pie', labels: summary.composition.map(i => i.label),
    values: summary.composition.map(i => i.bases), marker: {colors: summary.composition.map(i => i.color)},
    hole: 0.68, sort: false, textinfo: 'none', hovertemplate: '%{label}<br>%{value:,} bp (%{percent})<extra></extra>'}],
    {height: 270, margin: {l: 5, r: 5, t: 10, b: 10}, showlegend: false,
      annotations: [{xref: 'paper', yref: 'paper', x: 0.5, y: 0.5, showarrow: false,
        text: '<b>' + (span / 1000).toFixed(3) + ' kb</b><br>telomere', font: {size: 16, color: '#14263c'}}]},
    {responsive: true, displaylogo: false}).catch(() => {plot.textContent = 'Composition chart unavailable; percentages are listed alongside.';});
  add('p', 'Percent of bases in the TVR-inclusive interval. Only complete exact TVR matches are retained. Each base is counted once: canonical and TSQ take priority unless a longer TVR occurs in at least two consecutive copies. Equally long competing TVRs remain in an overlap slice. Unassigned bases are shown separately. Key Statistics and the read table use this same partition.', composition).className = 'note';
  return grid;
};
