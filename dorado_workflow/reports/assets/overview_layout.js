/* Length distributions lead; counts/composition share a row; heatmap follows. */
(() => {
  // Function: start.
  // Inputs: None; uses the current report/browser state.
  // Outputs: Initializes this report feature and registers its event listeners.
  const start=()=>{
    const grid=document.querySelector('#run-overview>.charts');if(!grid)return;
    grid.classList.add('overview-chart-grid');
    let style=document.getElementById('overview-chart-layout');
    if(!style){style=document.createElement('style');style.id='overview-chart-layout';document.head.appendChild(style);}
    style.textContent=`
      .overview-chart-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px;align-items:stretch}
      .overview-chart-grid>section{grid-column:auto!important;min-width:0;padding:20px;box-sizing:border-box;display:flex;flex-direction:column}
      .overview-chart-grid>section.overview-full-width{grid-column:1 / -1!important}
      .overview-chart-grid>section>*{flex-shrink:0}
      .overview-plot-frame{position:relative;flex:0 0 auto;min-width:0;width:100%;overflow:hidden;isolation:isolate}
      .overview-panel-header{flex:none;margin-bottom:2px}
      @media(min-width:1101px){.overview-chart-grid>section:not(.overview-full-width)>.overview-panel-header{min-height:104px;box-sizing:border-box}}
      .overview-panel-header.has-view-controls{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;column-gap:20px;row-gap:4px}
      .overview-panel-header.has-view-controls h2{margin:0}
      .overview-panel-header.has-view-controls .overview-panel-actions{justify-self:end;justify-content:flex-end;min-height:0}
      .overview-panel-header.has-view-controls>.graph-export-controls{grid-column:1 / -1}
      .overview-panel-header h2{font-size:var(--report-section-heading-size,23px);line-height:1.3;min-height:56px;margin:0 0 8px;display:flex;align-items:center;gap:12px}
      .overview-panel-header .number{flex-shrink:0;font-size:25px;width:40px;height:40px;line-height:40px}
      .overview-panel-actions{min-height:48px;display:flex;align-items:center;flex-wrap:wrap}
      .overview-panel-actions:empty{display:none}
      .overview-full-width .overview-panel-header h2{min-height:0}
      .overview-panel-actions .barcode-scale-controls{margin:0!important;gap:6px!important}
      .overview-panel-actions button{font-size:13px!important;padding:7px 11px!important}
      .overview-panel-header>.graph-export-controls{min-height:32px;margin:6px 0 0!important}
      .overview-chart-grid .js-plotly-plot{min-width:0;max-width:100%;box-sizing:border-box;margin:0!important}
      .overview-chart-grid>section>p.note:last-child{margin-top:auto;padding-top:12px;font-size:12px;line-height:1.5}
      .overview-chart-grid .read-composition-layout{min-width:0;flex:1;align-items:center}
      .overview-chart-grid .read-composition-legend{min-width:0;padding-left:12px;font-size:13px}
      @media(max-width:1100px){.overview-chart-grid{grid-template-columns:minmax(0,1fr)}.overview-panel-header h2{min-height:0}}
      @media(max-width:1000px){.overview-panel-header.has-view-controls{grid-template-columns:minmax(0,1fr)}.overview-panel-header.has-view-controls .overview-panel-actions{justify-self:start;justify-content:flex-start}}
    `;
    const sections=[...grid.children].filter(n=>n.tagName==='SECTION');
    const specs=[['Telomere Length by Barcode',2,'Telomere Length by Barcode'],
      ['Telomeric Reads by Barcode',3,'Telomeric Reads by Barcode'],['TVR patterns',4,null],
      ['Telomere Length by Chromosome',5,'Average Telomere Length by Chromosome']];
    for(const [match,number,title] of specs){
      // Panel identity survives TSQ-only, mismatch-only and combined titles.
      const section=sections.find(s=>Number(s.querySelector('h2 .number')?.textContent)===number)
        ||sections.find(s=>s.querySelector('h2')?.textContent.includes(match));if(!section)continue;
      section.style.gridColumn='auto';section.style.minWidth='0';grid.appendChild(section);
      section.classList.toggle('overview-full-width',number===2||number===5);
      const heading=section.querySelector('h2');
      const text=title||[...heading.childNodes].filter(node=>!node.classList?.contains('number')).map(node=>node.textContent).join('').trim();
      const badge=document.createElement('span');badge.className='number';badge.textContent=number;
      heading.replaceChildren(badge,document.createTextNode(text));
      let header=section.querySelector('.overview-panel-header');
      if(!header){header=document.createElement('div');header.className='overview-panel-header';section.prepend(header);}
      header.prepend(heading);
      let actions=header.querySelector('.overview-panel-actions');
      if(!actions){actions=document.createElement('div');actions.className='overview-panel-actions';header.appendChild(actions);}
      const switches=section.querySelector('.barcode-scale-controls');if(switches)actions.appendChild(switches);
      const exports=section.querySelector('.graph-export-controls');if(exports)actions.appendChild(exports);
      header.classList.toggle('has-view-controls',!!switches||!!exports);
      section.querySelectorAll('.histogram-heading').forEach(old=>{if(!old.children.length)old.remove();});
      for(const graph of section.querySelectorAll('.js-plotly-plot')){
        const heatmap=graph.data.find(trace=>trace.type==='heatmap');
        const height=number===2?720:number===5?Math.max(540,(heatmap?.y?.length||18)*22+130):380;
        Object.assign(graph.style,{width:'100%',maxWidth:'100%',height:height+'px',minHeight:height+'px'});
        if(!graph.closest('.read-composition-layout')) {
          let frame=graph;
          while(frame.parentElement!==section)frame=frame.parentElement;
          frame.classList.add('overview-plot-frame');
          Object.assign(frame.style,{width:'100%',minWidth:'0',maxWidth:'100%',height:height+'px',minHeight:height+'px'});
        }
        // The overview owns sizing here; do not race the scale controls' observer.
        graph.reportBarcodeResizeObserver?.disconnect();
        graph.reportHeatmapResize?.disconnect();graph.reportOverviewResize?.disconnect();
        let lastWidth=0;
        // Function: fit.
        // Inputs: None; uses the current report/browser state.
        // Outputs: Fits the comparison plot to its current layout container.
        const fit=()=>{
          const width=Math.floor(graph.getBoundingClientRect().width);
          if(width<200||(width===lastWidth&&graph.layout.width===width&&graph.layout.height===height))return;lastWidth=width;
          const updates={autosize:false,width,height};
          if(number===2||number===3)Object.assign(updates,{'margin.b':85,'margin.l':75,'margin.r':24});
          if(number===2)updates['margin.t']=graph.data.some(trace=>trace.meta?.barcodeDistributionLegend)?135:88;
          if(number===5)Object.assign(updates,{'margin.l':75,'margin.r':95,'margin.t':35,'margin.b':85,
            'xaxis.tickangle':-45,'xaxis.tickfont.size':12,'yaxis.tickfont.size':12});
          Plotly.relayout(graph,updates);
        };
        graph.reportOverviewResize=new ResizeObserver(()=>requestAnimationFrame(fit));
        if(graph.reportOverviewAfterPlot)graph.removeListener('plotly_afterplot',graph.reportOverviewAfterPlot);
        // Function: graph.reportOverviewAfterPlot.
        // Inputs: None; uses the current report/browser state.
        // Outputs: Resizes the overview chart after Plotly redraws it.
        graph.reportOverviewAfterPlot=()=>requestAnimationFrame(fit);
        graph.on('plotly_afterplot',graph.reportOverviewAfterPlot);
        graph.reportOverviewResize.observe(graph);requestAnimationFrame(fit);
      }
    }
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();
