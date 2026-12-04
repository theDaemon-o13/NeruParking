// Линейные иконки (stroke = currentColor)
window.ICONS = {
  car: '<path d="M12 46h76v18a6 6 0 0 1-6 6H18a6 6 0 0 1-6-6z"/><path d="M20 46l8-18a8 8 0 0 1 7-5h30a8 8 0 0 1 7 5l8 18"/><circle cx="27" cy="57" r="4.5"/><circle cx="73" cy="57" r="4.5"/><path d="M42 57h16"/><path d="M18 70v8M82 70v8"/>',
  parking: '<rect x="14" y="14" width="72" height="72" rx="18"/><path d="M40 70V30h14a11 11 0 0 1 0 22H40"/>',
  fuel: '<path d="M20 86V22a8 8 0 0 1 8-8h28a8 8 0 0 1 8 8v64M14 86h56M20 46h44"/><path d="M64 34h8a8 8 0 0 1 8 8v26a6 6 0 0 0 12 0V36l-12-12"/>',
  drop: '<path d="M50 12s28 30 28 50a28 28 0 0 1-56 0c0-20 28-50 28-50z"/>',
  card: '<rect x="10" y="24" width="80" height="54" rx="9"/><path d="M10 42h80M24 62h4M34 62h4M44 62h2M50 62h6M60 62h2"/>',
};
window.icon = (name, size, stroke = 7) => `<svg viewBox="0 0 100 100" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="${stroke}" stroke-linecap="round" stroke-linejoin="round">${ICONS[name]}</svg>`;
