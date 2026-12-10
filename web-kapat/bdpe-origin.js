/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Pinned KAPAT bundle guesses ports 7125 and 80. Restrict those two API
 * sockets to the page's existing same-origin Moonraker reverse proxy. No
 * authentication changes, credentials, or modifications to the JS bundle. */
window.WebSocket = class KapatSameOriginSocket extends window.WebSocket {
  constructor(url, protocols) {
    const endpoint = new URL(url, window.location.href);
    if (endpoint.hostname === window.location.hostname &&
        ((endpoint.port === '7125' && endpoint.pathname === '/klippysocket') ||
         (!endpoint.port && endpoint.pathname === '/websocket'))) {
      endpoint.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
      endpoint.host = location.host;
    }
    super(endpoint, protocols);
  }
};
