const API = window.location.origin;
const $ = (id) => document.getElementById(id);
let accessToken = localStorage.getItem('documind_access') || '';
let refreshToken = localStorage.getItem('documind_refresh') || '';
let authMode = 'login';
let docsTimer;
