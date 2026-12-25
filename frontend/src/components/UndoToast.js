import React from 'react';
import './UndoToast.css';

/** "Deleted “buy milk”. Undo", at the bottom of the screen for a few seconds. */
export default function UndoToast({ task, onUndo }) {
  return (
    <div className="undo-toast-region" role="status">
      {task && (
        <div className="undo-toast">
          <span className="undo-toast__text">Deleted “{task.description}”</span>
          <button type="button" className="undo-toast__btn" onClick={onUndo}>Undo</button>
        </div>
      )}
    </div>
  );
}
