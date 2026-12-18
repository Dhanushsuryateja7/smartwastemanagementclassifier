/**
 * Background animation disabled — using a clean static CSS ambient backdrop
 * in static/css/style.css with zero canvas/WebGL graphics.
 */
(function () {
  'use strict';
  const canvas = document.getElementById('bg-canvas');
  if (canvas) {
    canvas.style.display = 'none';
  }
})();
