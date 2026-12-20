# Design Document

## Overview
This document describes the design for a lightweight web application to monitor and control TP-Link Tapo P115 smart plugs. The application uses Python-kasa library for device communication, provides a web interface, and is deployable via Docker on ARM-based systems.

## Key Decisions
1. **Web Framework**: FastAPI chosen for async support, automatic API documentation, and performance
2. **Frontend**: Simple HTML/CSS/JavaScript with Chart.js for real-time graphs (no heavy frontend framework for lightweight deployment)
3. **Async Architecture**: Async/await pattern for concurrent communication with multiple smart plugs
4. **Configuration**: `.env` file for credentials + YAML for device/app settings; environment variables take highest priority
5. **Credentials**: `TAPO_USERNAME` and `TAPO_PASSWORD` loaded via `python-dotenv` from `.env`; required for KLAP authentication on Tapo P115 firmware
6. **Dockerization**: Single `Dockerfile` based on `python:3.12-slim` — natively supports aarch64 without compiling Rust for the `cryptography` package
7. **WebSocket messages**: Plain JSON objects — no binary framing overhead
8. **Scheduling**: Deferred to Optional/Future Enhancements; not part of the initial release
9. **Database**: No database required — configuration in files, runtime state in memory

## Architecture

```mermaid
graph TB
    subgraph "Docker Container"
        WebApp[FastAPI Application]
        Frontend[Static Frontend]
        Config[Configuration]
    end
    
    subgraph "External Systems"
        SmartPlug1[TP-Link Tapo P115 #1]
        SmartPlug2[TP-Link Tapo P115 #2]
        SmartPlugN[TP-Link Tapo P115 #N]
        User[Web Browser]
    end
    
    WebApp -->|HTTP/WebSocket| Frontend
    Frontend -->|REST API| WebApp
    User -->|HTTP| Frontend
    
    WebApp -->|Python-kasa Async| SmartPlug1
    WebApp -->|Python-kasa Async| SmartPlug2
    WebApp -->|Python-kasa Async| SmartPlugN
    
    Config -->|Loads| WebApp
```

## Components and Interfaces

### 1. Smart Plug Manager
- **Purpose**: Manages authenticated connections to TP-Link smart plugs
- **Interface**:
  ```python
  class SmartPlugManager:
      async def connect_all(self) -> List[SmartPlug]
      async def get_status(self, plug_id: str) -> PlugStatus
      async def control_plug(self, plug_id: str, command: str) -> ControlResult
      async def refresh_all(self) -> Dict[str, PlugStatus]
  ```
- **Authentication**: Instantiates each `IotPlug` / `SmartDevice` with `username` and `password` from `TAPO_USERNAME` / `TAPO_PASSWORD` env vars; python-kasa handles KLAP handshake automatically.

### 2. Web API Server (FastAPI)
- **Purpose**: Provides REST API endpoints for frontend
- **Key Endpoints**:
  - `GET /api/plugs` - List all configured smart plugs with current status
  - `GET /api/plugs/{plug_id}/status` - Get detailed status of specific plug
  - `POST /api/plugs/{plug_id}/control` - Send control command (on/off)
  - `GET /api/health` - System health check
  - `WebSocket /ws/updates` - Real-time status updates

### 3. Configuration Manager
- **Purpose**: Loads and manages application configuration
- **Sources** (in priority order, highest first):
  1. Explicit `environment:` keys in Docker Compose
  2. `.env` file (loaded by `python-dotenv`) — supplies `TAPO_USERNAME`, `TAPO_PASSWORD`, and optional overrides
  3. YAML configuration file
  4. Default values
- **Security**: `TAPO_USERNAME` and `TAPO_PASSWORD` are never written to logs or included in any API response
- **Configuration Structure**:
  ```yaml
  smart_plugs:
    - name: "Living Room Lamp"
      ip: "192.168.1.100"
      type: "p115"
    - name: "Kitchen Coffee Maker"
      ip: "192.168.1.101"
      type: "p115"

  polling_interval: 10  # seconds
  web_port: 8080
  log_level: "INFO"
  ```
- **`.env` example**:
  ```
  TAPO_USERNAME=user@example.com
  TAPO_PASSWORD=secret
  ```

### 4. Frontend Interface
- **Purpose**: User interface for monitoring and control
- **Components**:
  - Dashboard showing all plugs with status indicators
  - Detail view for each plug with power usage graphs
  - Control buttons (on/off)
  - Configuration interface
  - Real-time updates via WebSocket (plain JSON messages — no binary framing)
- **WebSocket message format**:
  ```json
  {
    "plug_id": "living-room-lamp",
    "is_on": true,
    "power_watts": 42.5,
    "voltage": 230.1,
    "current": 0.185,
    "last_update": "2026-12-20T22:00:00Z"
  }
  ```

## Data Models

### PlugStatus
```python
@dataclass
class PlugStatus:
    plug_id: str
    name: str
    is_on: bool
    power_watts: float
    voltage: Optional[float]
    current: Optional[float]
    total_energy: Optional[float]
    last_update: datetime
    connection_ok: bool
```

### ControlCommand
```python
@dataclass
class ControlCommand:
    action: Literal["on", "off", "toggle"]
    plug_id: str
    timestamp: datetime
```

## Error Handling

### Connection Errors
- **Retry Logic**: Exponential backoff for failed connections
- **Graceful Degradation**: Continue operation with available plugs
- **User Notification**: Clear error messages in UI

### API Errors
- **Standard HTTP Codes**: 400 for bad requests, 404 for not found, 500 for server errors
- **Detailed Error Responses**: JSON error messages with error codes

## Correctness Properties

Property 1: Connection Consistency
If a smart plug was successfully connected in the last polling cycle and remains reachable, subsequent status queries shall return valid data (not connection errors).
**Validates: Requirements 1.1, 1.2**

Property 2: State Monotonicity
When a control command (ON/OFF) is successfully sent to a smart plug, the next status read shall reflect the commanded state (within reasonable network delay).
**Validates: Requirements 3.1, 3.2**

Property 3: Configuration Persistence
Application configuration loaded at startup shall remain consistent throughout the application lifecycle unless explicitly modified.
**Validates: Requirements 6.1, 6.2**

Property 4: Error Isolation
Communication failure with one smart plug shall not affect communication with other smart plugs.
**Validates: Requirements 1.2, 1.3**

Property 5: UI-API Consistency
Information displayed in the web interface shall match the data returned by corresponding API endpoints.
**Validates: Requirements 4.2, 4.3**

Property 6: Control Feedback
After a control action is initiated via the web interface, the UI shall provide feedback (success/error) within a reasonable timeout.
**Validates: Requirements 3.4, 4.4**

These properties will be tested through integration tests with mock smart plug simulators and real device validation.

## Implementation Notes

### Python-kasa Integration
- Use async version of Python-kasa for concurrent device communication
- Pass `TAPO_USERNAME` and `TAPO_PASSWORD` from environment when instantiating each device; python-kasa performs the KLAP handshake automatically
- Handle device discovery and connection management
- Implement proper error handling for device communication failures

### Async Architecture Benefits
- Concurrent polling of multiple smart plugs
- Non-blocking web server for responsive UI
- Efficient resource usage on ARM hardware

### Docker Optimization for ARM
- Use `python:3.12-slim` as base image — pre-built wheels for `cryptography` are available for aarch64, eliminating the Rust compiler requirement that Alpine builds need
- Single `Dockerfile` for both aarch64 and x86_64; no separate `Dockerfile.arm` needed
- Include only necessary system libraries (`libssl`, `libffi` from slim base)

## Security Considerations
1. **Network Security**: Application runs on local network only
2. **Credential Safety**: `TAPO_USERNAME` and `TAPO_PASSWORD` are sourced from `.env`; `.env` is excluded from version control via `.gitignore`
3. **No Authentication on Web UI**: Initial version assumes trusted local network (can be added later if needed)
4. **Input Validation**: Validate all API inputs to prevent injection attacks
5. **Rate Limiting**: Implement basic rate limiting on control endpoints

## Performance Considerations
1. **Async I/O**: Use async throughout to handle multiple devices efficiently
2. **Caching**: Cache smart plug status with TTL to reduce device queries
3. **WebSocket Messages**: Plain JSON — simple and debuggable, adequate for 10-second polling cadence on a local network
4. **Memory Management**: Container is limited to 128 MB (`mem_limit: 128m`); runtime state is kept minimal to stay within this budget

## Deployment Architecture

### Docker Compose Setup
```yaml
version: '3.8'
services:
  smart-plug-monitor:
    build:
      context: .
      dockerfile: Dockerfile          # single file, works for aarch64 + x86_64
    ports:
      - "8080:8080"
    volumes:
      - /mnt/nas/smart-plug/config:/app/config
      - /mnt/nas/smart-plug/data:/app/data
      - /mnt/nas/smart-plug/logs:/app/logs
    env_file:
      - .env                           # loads TAPO_USERNAME, TAPO_PASSWORD
    environment:
      - CONFIG_FILE=/app/config/settings.yaml
      - LOG_LEVEL=INFO
    mem_limit: 128m
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"
    restart: unless-stopped
```

### Directory Structure
```
smart-plug-web-monitor/
├── Dockerfile                  # single image, aarch64 + x86_64
├── docker-compose.yml
├── .env                        # TAPO_USERNAME / TAPO_PASSWORD (not in VCS)
├── .env.example                # template committed to VCS
├── requirements.txt
├── config/
│   └── settings.yaml
├── src/
│   ├── main.py
│   ├── smart_plug_manager.py
│   ├── config_manager.py
│   ├── api/
│   │   ├── __init__.py
│   │   ├── endpoints.py
│   │   └── websocket.py
│   └── static/
│       ├── index.html
│       ├── css/
│       └── js/
├── tests/
└── logs/
```

> **NAS volumes** (at runtime): config, data, and logs are persisted to `/mnt/nas/smart-plug/{config,data,logs}` on the host.

This design provides a lightweight, efficient solution for monitoring and controlling TP-Link smart plugs on ARM-based hardware with simple Docker deployment.

## Optional / Future Enhancements
The following items are explicitly out of scope for the initial release and tracked as optional tasks:

- **ON/OFF Scheduling**: Timer-based schedules for smart plugs (supported by P115 firmware via python-kasa)
- **User Authentication**: Login for the web interface (useful if the device is exposed beyond the local LAN)
- **Energy Statistics & Reporting**: Historical energy data, charts, and CSV export
- **Push Notifications**: Email or webhook alerts on device state changes

## Testing Strategy

### Unit Tests
- Smart plug manager mock tests
- Configuration loading tests
- API endpoint tests

### Integration Tests
- Docker build and run tests
- End-to-end tests with simulated smart plugs
- ARM architecture compatibility tests

### Testing Approach
Given the nature of this application (device communication and web interface), we'll use:
1. **Mock-based unit tests** for smart plug communication logic
2. **Integration tests** with test Docker containers
3. **Manual testing** with actual TP-Link devices
4. **API contract tests** using FastAPI's automatic OpenAPI documentation

The correctness properties above will be validated through a combination of integration tests and real-world device validation.