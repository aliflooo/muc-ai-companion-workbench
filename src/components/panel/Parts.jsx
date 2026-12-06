/**
 * The parts card of the first prototype, without its icons: what needs attention, what
 * the project needs against what is there (need / have), what the camera cannot check,
 * and what is there but not needed. mockParts and liveParts in partsData.js make its contents.
 */
export function Parts({ meta, heading, alert, rows = [], available = [], unchecked = [], extras = [], extrasLabel = 'Extras', note }) {
  return (
    <section className="section parts" aria-labelledby="parts-title">
      <div className="section-head"><h2 id="parts-title">Parts</h2><span>{meta}</span></div>
      {heading && <small className={alert ? 'alert' : ''}>{heading}</small>}
      {rows.map(([text, count]) => <div className="part" key={text}><span>{text}</span><code>{count}</code></div>)}
      {available.length > 0 && <><small>Available parts · need / have</small><div className="part-tags">{available.map(tag => <span key={tag}>{tag}</span>)}</div></>}
      {unchecked.length > 0 && <><small>Also needed · the camera cannot check these</small><div className="part-tags extra">{unchecked.map(tag => <span key={tag}>{tag}</span>)}</div></>}
      {extras.length > 0 && <><small>{extrasLabel}</small><div className="part-tags extra">{extras.map(tag => <span key={tag}>{tag}</span>)}</div></>}
      {note && <p className="empty-note">{note}</p>}
    </section>
  );
}
