# Implementation Plan: Smart Plug Web Monitor

## Overview
This plan outlines the implementation tasks for building a lightweight web application to monitor and control TP-Link Tapo P115 smart plugs using Python-kasa, with Docker deployment on ARM-based systems.

## Tasks

### 1. Project Setup and Configuration
- [x] 1.1 Create project directory structure including `src/`, `tests/`, `config/`, `logs/`
  _Requirements: 5.1, 5.2, 6.1_
- [x] 1.2 Set up Python 3.12 virtual environment and `requirements.txt` / `requirements-dev.txt`
  _Requirements: 5.1_
- [x] 1.3 Create YAML configuration file structure and `.env.example` template with `TAPO_USERNAME` / `TAPO_PASSWORD` placeholders
  _Requirements: 6.1, 6.3, 6.4_

### 2. Core Smart Plug Integration
- [x] 2.1 Implement `SmartPlugManager` class with async connection handling; pass `TAPO_USERNAME` / `TAPO_PASSWORD` from env to each device for KLAP authentication
  _Requirements: 1.1, 1.2, 1.3, 1.4_
- [x] 2.2 Add status polling with 10-second interval and exponential-backoff error handling
  _Requirements: 2.1, 2.2, 2.3, 2.4_
- [x] 2.3 Implement on/off control functions with per-command error propagation
  _Requirements: 3.1, 3.2, 3.3_
- [x] 2.4 Create mock smart plug simulator for unit and integration tests
  _Requirements: 7.1, 7.2_

### 3. Web API Development
- [x] 3.1 Set up FastAPI application structure with lifespan startup/shutdown hooks
  _Requirements: 4.1, 4.2, 4.3_
- [x] 3.2 Implement REST API endpoints for plug status (`GET /api/plugs`, `GET /api/plugs/{id}/status`)
  _Requirements: 2.1, 2.2, 2.3, 4.2_
- [x] 3.3 Implement control API endpoint (`POST /api/plugs/{id}/control`) with error response
  _Requirements: 3.1, 3.2, 3.3_
- [x] 3.4 Add WebSocket endpoint (`/ws/updates`) broadcasting plain JSON status messages
  _Requirements: 2.4, 4.4_
- [x] 3.5 Create health check and diagnostics endpoint (`GET /api/health`)
  _Requirements: 7.3, 7.4_

### 4. Frontend Development
- [x] 4.1 Create HTML/CSS dashboard layout with responsive grid
  _Requirements: 4.1, 4.2, 4.3_
- [x] 4.2 Implement JavaScript fetch layer for REST API communication
  _Requirements: 4.2, 4.3, 4.4_
- [x] 4.3 Add WebSocket client that parses incoming JSON and refreshes UI in real-time
  _Requirements: 2.4, 4.4_
- [x] 4.4 Implement on/off control buttons with optimistic UI feedback and error display
  _Requirements: 3.1, 3.2, 3.3_
- [x] 4.5 Add power usage sparklines/charts using Chart.js
  _Requirements: 2.1, 4.3_

### 5. Configuration Management
- [x] 5.1 Implement `ConfigurationManager` class that loads `.env` via `python-dotenv` and merges YAML settings
  _Requirements: 6.1, 6.2, 6.3, 6.4_
- [x] 5.2 Wire `TAPO_USERNAME` / `TAPO_PASSWORD` from env into `SmartPlugManager`; ensure neither value is logged or returned by any API endpoint
  _Requirements: 1.4, 6.4_
- [x] 5.3 Add configuration validation with descriptive startup errors (e.g., missing credentials, invalid IP)
  _Requirements: 6.2, 7.4_

### 6. Dockerization
- [x] 6.1 Write single `Dockerfile` using `python:3.12-slim` base (supports aarch64 natively; no Rust compiler needed)
  _Requirements: 5.1_
- [x] 6.2 Write `docker-compose.yml` with `env_file: .env`, NAS volume mounts (`/mnt/nas/smart-plug/{config,data,logs}`), `mem_limit: 128m`, and log rotation (`max-size: 10m`, `max-file: 3`)
  _Requirements: 5.2, 5.3, 5.4_
- [x] 6.3 Add `.gitignore` entry for `.env`; commit `.env.example` with placeholder values
  _Requirements: 6.4_
- [x] 6.4 Smoke-test Docker build and `docker-compose up` on the target ARM board
  _Requirements: 5.1, 5.3_

### 7. Logging and Monitoring
- [x] 7.1 Implement structured logging throughout application
  _Requirements: 7.1, 7.2, 7.4_
- [x] 7.2 Add log rotation and file management
  _Requirements: 7.1_
- [x] 7.3 Create log viewing interface in web UI
  _Requirements: 7.1, 7.2_

### 8. Testing
- [x] 8.1 Write unit tests for SmartPlugManager
  _Requirements: 1.1, 1.2, 1.3_
- [x] 8.2 Write API endpoint tests
  _Requirements: 2.1, 3.1, 3.2_
- [x] 8.3 Create integration tests with mock plugs
  _Requirements: 2.4, 3.4_
- [x] 8.4 Test Docker deployment locally
  _Requirements: 5.1, 5.2, 5.3_
- [x] 8.5 Validate property tests from design correctness properties
  _Requirements: All correctness properties_

### 9. Documentation and Deployment
- [x] 9.1 Create README with setup instructions
  _Requirements: 5.1, 5.2, 6.1_
- [x] 9.2 Document configuration options and examples
  _Requirements: 6.1, 6.3_
- [x] 9.3 Create deployment guide for ARM systems
  _Requirements: 5.1, 5.2, 5.3_
- [x] 9.4 Test full deployment on ARM emulator or actual hardware
  _Requirements: 5.3_

### 10. Optional Enhancements
- [x] 10.6 Confirm dashboard turn-off commands before sending them
- [x]* 10.1 Add user authentication for web interface
- [x]* 10.2 Implement ON/OFF scheduling for smart plugs (deferred from initial release)
- [x]* 10.3 Add energy usage statistics, history, and CSV export
- [x]* 10.4 Improve mobile-responsive design
  _Requirements: 4.1_
- [x]* 10.5 Add notification system (email/webhook) for device state changes

## Task Dependency Graph

```json
{
"waves": [
  { "id": 0, "tasks": ["1.1", "1.2", "1.3"] },
  { "id": 1, "tasks": ["2.1", "2.2", "2.3", "5.1", "5.2"] },
  { "id": 2, "tasks": ["2.4", "3.1", "3.2", "3.3", "5.3"] },
  { "id": 3, "tasks": ["3.4", "3.5", "4.1", "4.2", "7.1"] },
  { "id": 4, "tasks": ["4.3", "4.4", "4.5", "6.1", "6.2"] },
  { "id": 5, "tasks": ["6.3", "6.4", "7.2", "7.3", "8.1"] },
  { "id": 6, "tasks": ["8.2", "8.3", "8.4", "8.5", "9.1"] },
  { "id": 7, "tasks": ["9.2", "9.3", "9.4", "10.1", "10.2", "10.3", "10.4", "10.5"] }
]
}
```

## Notes
- Base image is `python:3.12-slim` — pre-built aarch64 wheels for `cryptography` are available, so no Rust toolchain is required
- KLAP authentication requires `TAPO_USERNAME` and `TAPO_PASSWORD` from `.env`; never log or expose these values
- WebSocket messages use plain JSON — no binary framing
- NAS volumes (`/mnt/nas/smart-plug/`) provide persistent config, data, and logs across container restarts
- Container memory is capped at 128 MB; Docker log rotation is set to 10 MB × 3 files
- Scheduling is explicitly deferred to optional task 10.2 and is not part of the initial release
- Mock smart plug simulators enable full unit/integration testing without physical devices
