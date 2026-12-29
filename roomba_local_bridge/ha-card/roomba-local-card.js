/**
 * Roomba Local Card — Home Assistant custom Lovelace card
 * Works with MQTT vacuum entity from Roomba Local Bridge add-on.
 * Rooms come from entity attributes, commands go via HA services.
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

  get _cameraEntity() {
    return this._config.camera_entity || '';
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
        .hint { font-size: 0.75em; color: var(--secondary-text-color); margin-top: 2px; }
      </style>
      <div class="form">
        <label>
          Entity (vacuum)
          <input id="entity" type="text" value="${this._entity}" placeholder="vacuum.robby_2" />
          <span class="hint">MQTT Vacuum Entity aus dem Roomba Local Bridge Add-on</span>
        </label>
        <label>
          Kamera Entity (optional)
          <input id="camera_entity" type="text" value="${this._cameraEntity}" placeholder="camera.robby_karte" />
          <span class="hint">Zeigt die Raumkarte anstelle der Raum-Chips</span>
        </label>
      </div>
    `;
    this.shadowRoot.querySelectorAll('input').forEach((el) => {
      el.addEventListener('change', () => this._valueChanged());
    });
  }

  _valueChanged() {
    const entity = this.shadowRoot.getElementById('entity').value.trim();
    const camera_entity = this.shadowRoot.getElementById('camera_entity').value.trim();
    const newConfig = { ...this._config, entity };
    if (camera_entity) {
      newConfig.camera_entity = camera_entity;
    } else {
      delete newConfig.camera_entity;
    }
    this.dispatchEvent(
      new CustomEvent('config-changed', {
        detail: { config: newConfig },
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
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._config = {};
    this._selectedRooms = new Set();
    this._commandPending = false;
  }

  static getConfigElement() {
    return document.createElement('roomba-local-card-editor');
  }

  static getStubConfig() {
    return { entity: 'vacuum.robby_2' };
  }

  setConfig(config) {
    if (!config.entity) {
      throw new Error('Please define an entity');
    }
    this._config = { ...config };
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  // ---- commands via HA services -------------------------------------------

  async _sendCleanRooms() {
    if (this._commandPending || !this._hass) return;
    const selected = [...this._selectedRooms];
    if (selected.length === 0) {
      // No rooms selected = clean everywhere
      this._commandPending = true;
      this._render();
      try {
        await this._hass.callService('vacuum', 'start', {
          entity_id: this._config.entity,
        });
      } finally {
        this._commandPending = false;
        this._render();
      }
      return;
    }

    // Room-specific cleaning via MQTT clean_segment topic
    this._commandPending = true;
    this._render();
    try {
      const stateObj = this._hass.states[this._config.entity];
      const uid = this._getUniqueId(stateObj);
      await this._hass.callService('mqtt', 'publish', {
        topic: `roomba_bridge/${uid}/vacuum/clean_segment`,
        payload: JSON.stringify(selected),
      });
    } finally {
      this._commandPending = false;
      this._selectedRooms.clear();
      this._render();
    }
  }

  async _sendCommand(command) {
    if (this._commandPending || !this._hass) return;
    this._commandPending = true;
    this._render();
    try {
      const serviceMap = {
        stop: ['vacuum', 'stop'],
        pause: ['vacuum', 'pause'],
        dock: ['vacuum', 'return_to_base'],
        start: ['vacuum', 'start'],
      };
      const [domain, service] = serviceMap[command] || ['vacuum', command];
      await this._hass.callService(domain, service, {
        entity_id: this._config.entity,
      });
    } finally {
      this._commandPending = false;
      this._render();
    }
  }

  // ---- helpers ------------------------------------------------------------

  _getUniqueId(stateObj) {
    // Extract UID from entity attributes or derive from entity_id
    // The HA bridge uses the robot blid (lowercased, first 16 chars)
    // We can get it from the MQTT topic prefix used in attributes
    if (!stateObj) return 'roomba';
    // Try to get from entity registry (unique_id is the blid prefix)
    // Fallback: derive from entity_id
    const entityId = stateObj.entity_id || '';
    // The unique_id in discovery was "{blid_prefix}_vacuum", object_id was "robby_local"
    // For MQTT topics we need the blid prefix. It's in the state topic.
    // Best approach: check attributes for pmap_id presence (means our bridge)
    // The UID is the same prefix used in topics. We stored it as part of identifiers.
    // Since we control both ends, let's just check the entity context.
    const attrs = stateObj.attributes || {};
    // If we have rooms in attributes, this is our bridge entity
    // The topic UID matches the first part of unique_id: blid[:16].lower()
    // We can't directly get unique_id from stateObj, but we know the pattern
    // from device identifiers: "roomba_bridge_{blid}"
    // Simplest: use entity_id to derive — but that's fragile.
    // Better: store UID in attributes. For now, use a reasonable default.
    // The bridge publishes to roomba_bridge/{uid}/... where uid = blid[:16].lower()
    // Let's check if there's a way to get it. The json_attributes include pmap_id.
    // Actually the simplest: just hardcode the topic pattern and let the bridge
    // subscribe. We need the uid for the topic.
    //
    // Best solution: add uid to vacuum attributes in ha_mqtt.py publish_state.
    // For now, derive from entity: vacuum.robby_2 -> check unique_id via REST
    // Actually, we can just include uid in the json attributes!
    if (attrs._mqtt_uid) return attrs._mqtt_uid;
    // Fallback: try common pattern
    return 'roomba';
  }

  _getMapImageUrl() {
    if (!this._hass || !this._config.camera_entity) return null;
    const camState = this._hass.states[this._config.camera_entity];
    if (!camState) return null;
    const picUrl = camState.attributes.entity_picture;
    if (!picUrl) return null;
    // HA provides relative URLs like /api/camera_proxy/camera.robby_karte
    return picUrl;
  }

  _getRooms(stateObj) {
    if (!stateObj) return [];
    const attrs = stateObj.attributes || {};
    const roomsDict = attrs.rooms || {};
    // rooms is { "Wohnzimmer": "7", "Küche": "12", ... }
    return Object.entries(roomsDict).map(([name, id]) => ({ name, id: String(id) }));
  }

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
      cleaning: 'mdi:robot-vacuum',
      returning: 'mdi:home-import-outline',
      docked: 'mdi:battery-charging',
      idle: 'mdi:robot-vacuum-off',
      paused: 'mdi:pause-circle',
      error: 'mdi:alert-circle',
    };
    return icons[state] ?? 'mdi:robot-vacuum';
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

  _batteryIcon(level) {
    if (level == null) return 'mdi:battery-unknown';
    if (level >= 95) return 'mdi:battery';
    if (level >= 85) return 'mdi:battery-90';
    if (level >= 75) return 'mdi:battery-80';
    if (level >= 65) return 'mdi:battery-70';
    if (level >= 55) return 'mdi:battery-60';
    if (level >= 45) return 'mdi:battery-50';
    if (level >= 35) return 'mdi:battery-40';
    if (level >= 25) return 'mdi:battery-30';
    if (level >= 15) return 'mdi:battery-20';
    return 'mdi:battery-10';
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
    const rooms = this._getRooms(stateObj);
    const phase = attrs.phase || '';
    const error = attrs.error || 0;

    const isDocked = state === 'docked';
    const isCleaning = state === 'cleaning';
    const isReturning = state === 'returning';
    const pending = this._commandPending;
    const hasSelectedRooms = this._selectedRooms.size > 0;

    // Determine state color
    let stateColor = 'var(--subtext)';
    if (isCleaning) stateColor = 'var(--primary)';
    if (isReturning) stateColor = 'var(--warning, #ff9800)';
    if (state === 'error') stateColor = 'var(--danger)';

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
          width: 48px;
          height: 48px;
          border-radius: 50%;
          background: ${isCleaning ? 'var(--primary)' : 'var(--chip-bg)'};
          display: flex;
          align-items: center;
          justify-content: center;
          flex-shrink: 0;
          transition: background 0.3s;
        }
        .avatar ha-icon {
          --mdc-icon-size: 26px;
          color: ${isCleaning ? 'var(--on-primary)' : 'var(--text)'};
        }
        ${isCleaning ? `
        @keyframes pulse {
          0%, 100% { transform: scale(1); }
          50% { transform: scale(1.08); }
        }
        .avatar { animation: pulse 2s ease-in-out infinite; }
        ` : ''}
        .header-info { flex: 1; min-width: 0; }
        .robot-name {
          font-size: 1.1em;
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
          color: ${stateColor};
          font-weight: 500;
        }
        .battery-badge {
          display: flex;
          align-items: center;
          gap: 4px;
          background: var(--chip-bg);
          border-radius: 20px;
          padding: 4px 10px;
          font-size: 0.85em;
          font-weight: 600;
          color: var(--text);
          margin-left: auto;
          flex-shrink: 0;
        }
        .battery-badge ha-icon {
          --mdc-icon-size: 18px;
          color: ${battery != null && battery <= 20 ? 'var(--danger)' : 'var(--subtext)'};
        }

        /* Map */
        .map-container {
          border-radius: 10px;
          overflow: hidden;
          background: var(--chip-bg);
          position: relative;
        }
        .map-container img {
          width: 100%;
          display: block;
          object-fit: contain;
          max-height: 300px;
        }
        .map-placeholder {
          padding: 40px 16px;
          text-align: center;
          color: var(--subtext);
          font-size: 0.85em;
        }

        /* Rooms */
        .section-label {
          font-size: 0.75em;
          font-weight: 600;
          text-transform: uppercase;
          letter-spacing: 0.08em;
          color: var(--subtext);
          margin-bottom: 8px;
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
          padding: 6px 16px;
          font-size: 0.88em;
          font-weight: 500;
          background: var(--chip-bg);
          color: var(--text);
          transition: all 0.15s ease;
          user-select: none;
          -webkit-user-select: none;
          -webkit-tap-highlight-color: transparent;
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
        }
        button {
          flex: 1;
          border: none;
          border-radius: 10px;
          padding: 11px 12px;
          font-size: 0.9em;
          font-weight: 600;
          cursor: pointer;
          transition: all 0.15s ease;
          display: flex;
          align-items: center;
          justify-content: center;
          gap: 6px;
        }
        button:active { transform: scale(0.97); }
        button:disabled {
          opacity: 0.4;
          cursor: not-allowed;
          transform: none;
        }
        button ha-icon { --mdc-icon-size: 18px; }
        .btn-clean {
          background: var(--primary);
          color: var(--on-primary);
        }
        .btn-clean:not(:disabled):hover { filter: brightness(1.1); }
        .btn-clean.has-rooms {
          background: var(--primary);
          position: relative;
        }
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
          width: 16px;
          height: 16px;
          border: 2px solid rgba(255,255,255,0.4);
          border-top-color: #fff;
          border-radius: 50%;
          animation: spin 0.7s linear infinite;
        }

        /* Room count badge on clean button */
        .room-count {
          background: rgba(255,255,255,0.3);
          border-radius: 10px;
          padding: 1px 7px;
          font-size: 0.8em;
          margin-left: 2px;
        }
      </style>

      <ha-card>
        <!-- Header -->
        <div class="header">
          <div class="avatar">
            <ha-icon icon="${this._statusIcon(state)}"></ha-icon>
          </div>
          <div class="header-info">
            <div class="robot-name">${name}</div>
            <div class="status-row">
              ${this._statusLabel(state)}${phase && phase !== state ? ` · ${phase}` : ''}
            </div>
          </div>
          ${battery !== null ? `
          <div class="battery-badge">
            <ha-icon icon="${this._batteryIcon(battery)}"></ha-icon>
            ${battery}%
          </div>` : ''}
        </div>

        <!-- Room selection: map or chips -->
        ${this._config.camera_entity ? `
        <div class="map-container">
          ${this._getMapImageUrl() ? `
            <img src="${this._getMapImageUrl()}" alt="Raumkarte" />
          ` : `
            <div class="map-placeholder">
              <ha-icon icon="mdi:map-outline" style="--mdc-icon-size:32px;opacity:0.5"></ha-icon>
              <div style="margin-top:8px">Karte wird geladen...</div>
            </div>
          `}
        </div>
        ` : `
        <div>
          <div class="section-label">Räume auswählen</div>
          <div class="rooms">
            ${rooms.length === 0
              ? '<span class="no-rooms">Keine Räume verfügbar</span>'
              : rooms.map(r => `
                <div class="room-chip${this._selectedRooms.has(r.id) ? ' selected' : ''}"
                     data-room-id="${r.id}">
                  ${r.name}
                </div>`).join('')
            }
          </div>
        </div>
        `}

        <!-- Action buttons -->
        <div class="actions">
          <button class="btn-clean${hasSelectedRooms ? ' has-rooms' : ''}" id="btn-clean" ${pending ? 'disabled' : ''}>
            ${pending ? '<span class="spinner"></span>' : `<ha-icon icon="mdi:play"></ha-icon>`}
            ${hasSelectedRooms
              ? `Reinigen <span class="room-count">${this._selectedRooms.size}</span>`
              : 'Alles reinigen'}
          </button>
          <button class="btn-stop" id="btn-stop" ${pending || isDocked ? 'disabled' : ''}>
            <ha-icon icon="mdi:stop"></ha-icon>
            Stopp
          </button>
          <button class="btn-dock" id="btn-dock" ${pending || isDocked ? 'disabled' : ''}>
            <ha-icon icon="mdi:home"></ha-icon>
            Dock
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
    if (cleanBtn) cleanBtn.addEventListener('click', () => this._sendCleanRooms());

    const stopBtn = this.shadowRoot.getElementById('btn-stop');
    if (stopBtn) stopBtn.addEventListener('click', () => this._sendCommand('stop'));

    const dockBtn = this.shadowRoot.getElementById('btn-dock');
    if (dockBtn) dockBtn.addEventListener('click', () => this._sendCommand('dock'));
  }
}

customElements.define('roomba-local-card', RoombaLocalCard);

window.customCards = window.customCards || [];
window.customCards.push({
  type: 'roomba-local-card',
  name: 'Roomba Local Card',
  description: 'Roomba Steuerung mit Raumauswahl',
  preview: false,
  documentationURL: 'https://github.com/checkelmann/roomba-local-bridge',
});
