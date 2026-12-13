import { Rich } from '../../lib/text.jsx';
import { MOCK_MODE } from '../../state/mode.js';
import { useEffect, useRef } from 'react';
import { BOXES, IMAGES } from '../../data/lab.js';
import { BoardReadings } from './BoardReadings.jsx';
import { CameraView } from './Camera.jsx';
import { LiveCamera } from './LiveCamera.jsx';
import { Parts } from './Parts.jsx';
import { liveParts, mockParts } from './partsData.js';
import { useLiveReading, useLiveStatus } from './useLiveCamera.js';
import { useSensing } from './useSensing.js';

// Keep the camera visible throughout the lab, regardless of the internal phase.
export function ContextPanel({ state }) {
  const ref = useRef(null);
  useEffect(() => {
    if (state.highlight && window.matchMedia('(max-width: 1000px)').matches) {
      ref.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }, [state.highlight]);
  const frame = MOCK_MODE ? cameraFrame(state) : null;
  // Outside the mock demo the camera is the real one, and the parts are what its scanner reads
  const status = useLiveStatus(!MOCK_MODE);
  const vision = useLiveReading(!MOCK_MODE && status.reading);
  const sensing = useSensing(!MOCK_MODE);
  const board = sensing.board;
  const stepIndex = state.scene === 'build' && state.project
    ? state.project.steps.findIndex((_, i) => !state.completed.includes(i + 1))
    : -1;
  const step = state.project?.steps[stepIndex];
  return (
    <aside className="panel camera-panel" aria-label="Camera, board readings and parts" ref={ref}>
      {step && <div className="bench-step">
        <span>Step {stepIndex + 1} of {state.project.steps.length}</span>
        <strong>{step.title}</strong>
        {step.detail && <p><Rich text={step.detail} /></p>}
      </div>}
      <div className="panel-body scroll">
        {!MOCK_MODE && (!status.video || !board?.connected) && (
          <EquipmentStatus camera={status} board={board} planning={state.scene !== 'build'} />
        )}
        {(MOCK_MODE || status.video) && <section className="section">
          <div className="section-head"><h2>Overhead camera</h2></div>
          {MOCK_MODE ? <><CameraView {...frame} live={false} flash={state.highlight} /><p className="camera-preview-note">Simulated preview. Live camera integration in progress.</p></> : <LiveCamera status={status} />}
        </section>}
        {(MOCK_MODE || board?.connected) && <BoardReadings sensing={MOCK_MODE ? undefined : sensing} />}
        {(MOCK_MODE || state.project || vision) && <Parts {...(MOCK_MODE ? mockParts(state) : liveParts(vision, state.project))} />}
      </div>
    </aside>
  );
}

function EquipmentStatus({ camera, board, planning }) {
  const missing = [!camera.video && 'Camera', !board?.connected && 'Board'].filter(Boolean);
  const checking = (!camera.video && camera.tone === 'busy') || (!board?.connected && (!board || board.tone === 'busy'));
  const devices = missing.length === 2 ? 'Camera and board' : missing[0];
  return (
    <section className="section equipment-status">
      <h2>{checking ? 'Checking equipment…' : `${devices} offline`}</h2>
      <p>{planning ? 'You can still plan a circuit.' : 'You can follow the plan and mark steps complete.'}</p>
      <details>
        <summary>Set up equipment</summary>
        {!camera.video && <p><strong>Overhead camera</strong> {camera.message}</p>}
        {!board?.connected && <p><strong>Sensing board</strong> {board?.message || 'Checking the board connection…'}</p>}
      </details>
    </section>
  );
}

function cameraFrame(state) {
  switch (state.scene) {
    case 'setup': {
      const scanned = state.messages.some(m => m.kind === 'runlog');
      return { src: IMAGES.emptyBoard, alt: 'Empty breadboard and Arduino', overlays: scanned ? [
        { box: BOXES.row1, tone: 'info', label: 'Row 1', place: 'bottom' },
        { box: BOXES.plusRail, tone: state.setup.railConfirmed ? 'good' : 'bad', label: state.setup.railConfirmed ? '+ rail' : '+ rail?' },
      ] : [] };
    }
    case 'parts': return { src: IMAGES.partsOnTable, alt: 'Parts on the workbench', overlays: state.parts.scanned ? [
      { box: BOXES.table220, tone: 'good', label: '220Ω ×2' },
      { box: BOXES.table10k, tone: 'warn', label: '10kΩ · set aside', place: 'right' },
      { box: BOXES.tableLeds, tone: 'good' },
      { box: BOXES.tableJumpers, tone: 'good' },
      { box: BOXES.tableButton, dashed: true },
      { box: BOXES.tableCap, dashed: true },
    ] : [] };
    case 'build': return buildCamera(state);
    case 'test':
    case 'done': return { src: IMAGES.ledLit, alt: 'LED circuit preview', overlays: [
      { box: BOXES.resistor, tone: 'good', label: '220Ω' },
      { box: BOXES.ledLit, tone: 'good', label: 'Lit', place: 'right' },
    ] };
    case 'debug': return { src: IMAGES.lab4, alt: 'Three LEDs wired to an Arduino Uno', overlays: [
      { box: BOXES.lab4Led1, tone: 'good', label: 'Red' },
      { box: BOXES.lab4Led2, tone: 'good', label: 'Yellow' },
      { box: BOXES.lab4Led3, tone: state.debug.fixed ? 'good' : 'bad', label: state.debug.fixed ? 'Green' : 'Green · dark' },
    ] };
    default: return { src: IMAGES.partsOnTable, alt: 'Parts and breadboard on the workbench' };
  }
}

function buildCamera(state) {
  const { step, statuses } = state.build;
  if (step <= 2) return { src: IMAGES.partsOnTable, alt: 'Empty breadboard; parts on the table', overlays: [] };
  if (step <= 4) {
    const unsure = statuses[3] === 'unsure';
    return {
      src: IMAGES.ledUnsure, alt: 'Breadboard with rail jumpers and the LED across rows 3 and 4',
      overlays: unsure ? [
        { box: BOXES.row3, tone: 'info', fill: 'rgba(35,131,226,.16)' },
        { box: BOXES.row4, tone: 'info', fill: 'rgba(35,131,226,.16)' },
        { box: BOXES.ledLeaning, tone: 'warn', label: 'Can’t see the legs', dashed: true },
      ] : [{ box: BOXES.ledLeaning, tone: 'good', label: 'LED · rows 3–4' }],
    };
  }
  if (statuses[5] === 'fix') {
    return {
      src: IMAGES.wrongResistor, alt: 'A 10k resistor in rows 1 to 3; two 220 ohm resistors on the left of the table',
      overlays: [
        { box: BOXES.resistor, tone: 'bad', label: '10kΩ · expected 220Ω' },
        { box: BOXES.spare220, dashed: true },
        { box: BOXES.led },
      ],
    };
  }
  return { src: IMAGES.ledLit, alt: 'The 220 ohm resistor in rows 1 to 3 and the LED lit', overlays: [{ box: BOXES.resistor, tone: 'good', label: '220Ω', place: 'bottom' }] };
}

