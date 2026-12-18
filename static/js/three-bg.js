/**
 * Legacy full-screen WebGL background retired in favor of a lightweight,
 * clean CSS ambient gradient backdrop in static/css/style.css.
 */
(function () {
  'use strict';
  const canvas = document.getElementById('three-bg-canvas');
  if (canvas) {
    canvas.style.display = 'none';
  }
})();
