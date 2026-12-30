// --- Wave 1 (#460 #5): Retired duplicate in-canvas three-axis strip ---
// Navigation controls (Chat / Board / Home / Topology) live once in the global
// top header, and Schedule lives inside Board's peer view switcher. This module
// ensures any legacy #homeAxisStrip node is never mounted inside Topology.
function initHomeAxis() {
 const stale = $('homeAxisStrip');
 if (stale && stale.parentNode) stale.parentNode.removeChild(stale);
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initHomeAxis);
else initHomeAxis();
