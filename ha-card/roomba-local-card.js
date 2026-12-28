/**
 * Roomba Local Card — Home Assistant custom Lovelace card
 * Communicates with the roomba-local-bridge API for local-first control.
 */

// ---------------------------------------------------------------------------
// Editor
// ---------------------------------------------------------------------------
class RoombaLocalCardEditor extends HTMLElement {
  constructor() {
    super();
    this._config = {};
  }

  setConfig(config) {
    this._config = { ...config };
    this._render();
  }

  get _entity() {
    return this._config.entity || '';
  }

  get _bridgeUrl() {
    return this._config.bridge_url || 'http://homeassistant.local:8099';
  }

  _render() {
    if (!this.shadowRoot) {
      this.attachShadow({ mode: 'open' });
    }
    this.shadowRoot.innerHTML = `
      <style>
        .form { display: flex; flex-direction: column; gap: 12px; padding: 16px 0; }
        label { font-size: 0.85em; font-weight: 500; color: var(--secondary-text-color); display: flex; flex-direction: column; gap: 4px; }
        input {
          background: var(--input-fill-color, var(--secondary-background-color));
          border: 1px solid var(--divider-color);
          border-radius: 6px;
          color: var(--primary-text-color);
          font-size: 1em;
          padding: 8px 10px;
          outline: none;
          transition: border-color 0.2s;
        }
        input:focus { border-color: var(--primary-color); }
      </style>
      <div class="form">
        <label>
          Entity (vacuum)
          <input id="entity" type="text" value="${this._entity}" placeholder="vacuum.roomba" />
        </label>
        <label>
          Bridge URL
          <input id="bridge_url" type="text" value="${this._bridgeUrl}" placeholder="http://homeassistant.local:8099" />
        </label>
      </div>
    `;
    this.shadowRoot.querySelectorAll('input').forEach((el) => {
      el.addEventListener('change', () => this._valueChanged());
    });
  }

  _valueChanged() {
    const entity = this.shadowRoot.getElementById('entity').value.trim();
    const bridge_url = this.shadowRoot.getElementById('bridge_url').value.trim();
    this.dispatchEvent(
      new CustomEvent('config-changed', {
        detail: { config: { ...this._config, entity, bridge_url } },
        bubbles: true,
        composed: true,
      })
    );
  }
}

customElements.define('roomba-local-card-editor', RoombaLocalCardEditor);

// ---------------------------------------------------------------------------
// Card
// ---------------------------------------------------------------------------
class RoombaLocalCard extends HTMLElement {
  // ---- lifecycle ----------------------------------------------------------

  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._config = {};
    this._rooms = [];
    this._selectedRooms = new Set();
    this._loadingRooms = false;
    this._commandPending = false;
  }

  static getConfigElement() {
    return document.createElement('roomba-local-card-editor');
  }

  static getStubConfig() {
    return { entity: 'vacuum.roomba', bridge_url: 'http://homeassistant.local:8099' };
  }

  setConfig(config) {
    if (!config.entity) {
      throw new Error('Please define an entity');
    }
    this._config = {
      bridge_url: 'http://homeassistant.local:8099',
      ...config,
    };
    this._fetchRooms();
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  // ---- data ---------------------------------------------------------------

  async _fetchRooms() {
    if (this._loadingRooms) return;
    this._loadingRooms = true;
    try {
      const res = await fetch(`${this._config.bridge_url}/api/rooms`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      this._rooms = Array.isArray(data) ? data : data.rooms ?? [];
    } catch (e) {
      console.warn('[roomba-local-card] Could not fetch rooms:', e);
      this._rooms = [];
    } finally {
      this._loadingRooms = false;
      this._render();
    }
  }

  async _sendClean() {
    if (this._commandPending) return;
    this._commandPending = true;
    this._render();
    try {
      const rooms = [...this._selectedRooms];
      const body = rooms.length > 0 ? { rooms } : {};
      const res = await fetch(`${this._config.bridge_url}/api/robot/clean`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        const text = await res.text();
        console.error('[roomba-local-card] Clean failed:', text);
      }
    } catch (e) {
      console.error('[roomba-local-card] Clean error:', e);
    } finally {
      this._commandPending = false;
      this._render();
    }
  }

  async _sendCommand(command) {
    if (this._commandPending) return;
    this._commandPending = true;
    this._render();
    try {
      const res = await fetch(`${this._config.bridge_url}/api/robot/command`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ command }),
      });
      if (!res.ok) {
        const text = await res.text();
        console.error('[roomba-local-card] Command failed:', text);
      }
    } catch (e) {
      console.error('[roomba-local-card] Command error:', e);
    } finally {
      this._commandPending = false;
      this._render();
    }
  }

  // ---- helpers ------------------------------------------------------------

  _toggleRoom(roomId) {
    if (this._selectedRooms.has(roomId)) {
      this._selectedRooms.delete(roomId);
    } else {
      this._selectedRooms.add(roomId);
    }
    this._render();
  }

  _statusIcon(state) {
    const icons = {
      cleaning: '🧹',
      returning: '🔄',
      docked: '🔋',
      idle: '💤',
      paused: '⏸',
      error: '⚠️',
    };
    return icons[state] ?? '🤖';
  }

  _statusLabel(state) {
    const labels = {
      cleaning: 'Reinigt',
      returning: 'Kehrt zurück',
      docked: 'Angedockt',
      idle: 'Bereit',
      paused: 'Pausiert',
      error: 'Fehler',
      unavailable: 'Nicht verfügbar',
      unknown: 'Unbekannt',
    };
    return labels[state] ?? state;
  }

  // ---- render -------------------------------------------------------------

  _render() {
    if (!this._config) return;

    const hass = this._hass;
    const stateObj = hass ? hass.states[this._config.entity] : null;
    const state = stateObj ? stateObj.state : 'unknown';
    const attrs = stateObj ? stateObj.attributes : {};
    const name = attrs.friendly_name ?? this._config.entity;
    const battery = attrs.battery_level ?? attrs.battery ?? null;

    const isDocked = state === 'docked';
    const isCleaning = state === 'cleaning';
    const pending = this._commandPending;

    this.shadowRoot.innerHTML = `
      <style>
        :host {
          --card-bg: var(--ha-card-background, var(--card-background-color, #fff));
          --primary: var(--primary-color, #03a9f4);
          --on-primary: var(--text-primary-color, #fff);
          --chip-bg: var(--secondary-background-color, #f5f5f5);
          --chip-selected-bg: var(--primary-color, #03a9f4);
          --chip-selected-fg: var(--text-primary-color, #fff);
          --text: var(--primary-text-color, #212121);
          --subtext: var(--secondary-text-color, #757575);
          --divider: var(--divider-color, #e0e0e0);
          --danger: var(--error-color, #db4437);
          --radius: 12px;
          display: block;
        }

        ha-card {
          background: var(--card-bg);
          border-radius: var(--radius);
          box-shadow: var(--ha-card-box-shadow, 0 2px 8px rgba(0,0,0,.12));
          padding: 16px;
          display: flex;
          flex-direction: column;
          gap: 14px;
          font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif);
          color: var(--text);
        }

        /* Header */
        .header {
          display: flex;
          align-items: center;
          gap: 12px;
        }
        .avatar {
          width: 44px;
          height: 44px;
          border-radius: 50%;
          background: var(--chip-bg);
          display: flex;
          align-items: center;
          justify-content: center;
          font-size: 1.5em;
          flex-shrink: 0;
        }
        .header-info { flex: 1; min-width: 0; }
        .robot-name {
          font-size: 1.05em;
          font-weight: 600;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .status-row {
          display: flex;
          align-items: center;
          gap: 6px;
          margin-top: 2px;
          font-size: 0.85em;
          color: var(--subtext);
        }
        .battery-badge {
          display: flex;
          align-items: center;
          gap: 3px;
          background: var(--chip-bg);
          border-radius: 20px;
          padding: 2px 8px;
          font-size: 0.82em;
          font-weight: 500;
          color: var(--subtext);
          margin-left: auto;
          flex-shrink: 0;
        }

        /* Rooms */
        .section-label {
          font-size: 0.75em;
          font-weight: 600;
          text-transform: uppercase;
          letter-spacing: 0.08em;
          color: var(--subtext);
        }
        .rooms {
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
        }
        .room-chip {
          cursor: pointer;
          border: 1.5px solid var(--divider);
          border-radius: 20px;
          padding: 5px 14px;
          font-size: 0.88em;
          font-weight: 500;
          background: var(--chip-bg);
          color: var(--text);
          transition: background 0.15s, border-color 0.15s, color 0.15s, transform 0.1s;
          user-select: none;
          -webkit-user-select: none;
        }
        .room-chip:hover { filter: brightness(0.95); }
        .room-chip:active { transform: scale(0.96); }
        .room-chip.selected {
          background: var(--chip-selected-bg);
          border-color: var(--chip-selected-bg);
          color: var(--chip-selected-fg);
        }
        .no-rooms {
          font-size: 0.85em;
          color: var(--subtext);
          font-style: italic;
        }

        /* Actions */
        .actions {
          display: flex;
          gap: 8px;
          flex-wrap: wrap;
        }
        button {
          flex: 1;
          min-width: 80px;
          border: none;
          border-radius: 8px;
          padding: 10px 12px;
          font-size: 0.9em;
          font-weight: 600;
          cursor: pointer;
          transition: filter 0.15s, transform 0.1s, opacity 0.15s;
          letter-spacing: 0.02em;
        }
        button:active { transform: scale(0.97); }
        button:disabled {
          opacity: 0.45;
          cursor: not-allowed;
          transform: none;
        }
        .btn-clean {
          background: var(--primary);
          color: var(--on-primary);
        }
        .btn-clean:not(:disabled):hover { filter: brightness(1.1); }
        .btn-stop {
          background: var(--chip-bg);
          color: var(--text);
          border: 1.5px solid var(--divider);
        }
        .btn-stop:not(:disabled):hover { filter: brightness(0.95); }
        .btn-dock {
          background: var(--chip-bg);
          color: var(--text);
          border: 1.5px solid var(--divider);
        }
        .btn-dock:not(:disabled):hover { filter: brightness(0.95); }

        /* Spinner */
        @keyframes spin { to { transform: rotate(360deg); } }
        .spinner {
          display: inline-block;
          width: 14px;
          height: 14px;
          border: 2px solid rgba(255,255,255,0.4);
          border-top-color: #fff;
          border-radius: 50%;
          animation: spin 0.7s linear infinite;
          vertical-align: middle;
        }
      </style>

      <ha-card>
        <!-- Header -->
        <div class="header">
          <div class="avatar">${this._statusIcon(state)}</div>
          <div class="header-info">
            <div class="robot-name">${name}</div>
            <div class="status-row">
              <span>${this._statusLabel(state)}</span>
            </div>
          </div>
          ${battery !== null ? `<div class="battery-badge">🔋 ${battery}%</div>` : ''}
        </div>

        <!-- Room chips -->
        <div>
          <div class="section-label">Räume</div>
          <div class="rooms" style="margin-top:8px">
            ${
              this._loadingRooms
                ? '<span class="no-rooms">Lade Räume…</span>'
                : this._rooms.length === 0
                ? '<span class="no-rooms">Keine Räume konfiguriert</span>'
                : this._rooms
                    .map(
                      (r) => `
                  <div class="room-chip${this._selectedRooms.has(r.id) ? ' selected' : ''}"
                       data-room-id="${r.id}">
                    ${r.name ?? r.id}
                  </div>`
                    )
                    .join('')
            }
          </div>
        </div>

        <!-- Action buttons -->
        <div class="actions">
          <button class="btn-clean" id="btn-clean" ${pending ? 'disabled' : ''}>
            ${pending && isCleaning ? '<span class="spinner"></span> ' : '🧹 '}Reinigen
          </button>
          <button class="btn-stop" id="btn-stop" ${pending || isDocked ? 'disabled' : ''}>
            ⏹ Stoppen
          </button>
          <button class="btn-dock" id="btn-dock" ${pending || isDocked ? 'disabled' : ''}>
            🔋 Andocken
          </button>
        </div>
      </ha-card>
    `;

    // Event listeners
    this.shadowRoot.querySelectorAll('.room-chip').forEach((chip) => {
      chip.addEventListener('click', () => {
        this._toggleRoom(chip.dataset.roomId);
      });
    });

    const cleanBtn = this.shadowRoot.getElementById('btn-clean');
    if (cleanBtn) cleanBtn.addEventListener('click', () => this._sendClean());

    const stopBtn = this.shadowRoot.getElementById('btn-stop');
    if (stopBtn) stopBtn.addEventListener('click', () => this._sendCommand('stop'));

    const dockBtn = this.shadowRoot.getElementById('btn-dock');
    if (dockBtn) dockBtn.addEventListener('click', () => this._sendCommand('dock'));
  }
}

customElements.define('roomba-local-card', RoombaLocalCard);

// Register the card with the Lovelace card picker
window.customCards = window.customCards || [];
window.customCards.push({
  type: 'roomba-local-card',
  name: 'Roomba Local Card',
  description: 'Local-first Roomba control card with room selection',
  preview: false,
  documentationURL: 'https://github.com/checkelmann/roomba-local-bridge',
});
