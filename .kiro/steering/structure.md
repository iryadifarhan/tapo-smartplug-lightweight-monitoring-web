# Project Structure

## Smart Plug Web Monitor

```
smart-plug-web-monitor/
├── .kiro/                          # Kiro configuration
│   └── specs/
│       └── smart-plug-web-monitor/ # Feature specification
│           ├── .config.kiro
│           ├── requirements.md
│           ├── design.md
│           └── tasks.md
├── src/                            # Application source code
│   ├── __init__.py
│   ├── main.py                     # FastAPI application entry point
│   ├── smart_plug_manager.py       # Smart plug communication
│   ├── config_manager.py           # Configuration management
│   ├── models.py                   # Data models (Pydantic)
│   ├── api/                        # API endpoints
│   │   ├── __init__.py
│   │   ├── endpoints.py            # REST API endpoints
│   │   └── websocket.py            # WebSocket handlers
│   └── static/                     # Frontend files
│       ├── index.html
│       ├── css/
│       │   └── style.css
│       └── js/
│           ├── app.js
│           └── charts.js
├── tests/                          # Test suite
│   ├── __init__.py
│   ├── conftest.py                 # Test fixtures
│   ├── test_smart_plug_manager.py
│   ├── test_api_endpoints.py
│   └── test_integration.py
├── config/                         # Configuration files
│   ├── settings.yaml               # Main configuration
│   └── example_settings.yaml       # Example configuration
├── logs/                           # Application logs
│   └── .gitkeep
├── Dockerfile                      # x86_64 Docker build
├── Dockerfile.arm                  # ARM/aarch64 Docker build
├── docker-compose.yml              # Docker Compose configuration
├── docker-compose.arm.yml          # ARM-specific Docker Compose
├── requirements.txt               # Production dependencies
├── requirements-dev.txt            # Development dependencies
├── pyproject.toml                  # Python project configuration
├── .pre-commit-config.yaml         # Git pre-commit hooks
├── .dockerignore                   # Docker ignore patterns
├── .gitignore                      # Git ignore patterns
└── README.md                       # Project documentation
```

## Key Directories

### src/
Contains all application source code, organized by functionality:
- **main.py**: Application entry point with FastAPI setup
- **smart_plug_manager.py**: Core smart plug communication logic
- **api/**: REST API and WebSocket endpoints
- **static/**: Frontend HTML, CSS, and JavaScript files

### tests/
Comprehensive test suite including:
- Unit tests for individual components
- Integration tests with mock smart plugs
- API endpoint tests
- Docker deployment tests

### config/
Configuration management:
- **settings.yaml**: Main application configuration
- Environment-specific configurations
- Smart plug definitions (IP addresses, names)

### Root Directory
Build and deployment files:
- **Dockerfile**: Container definitions for different architectures
- **docker-compose.yml**: Service orchestration
- **requirements.txt**: Python dependency management

## Build Outputs
- **Docker images**: Built for both x86_64 and ARM architectures
- **Python virtual environment**: Local development environment
- **Log files**: Stored in logs/ directory
- **Configuration backups**: In config/ directory

## Development Workflow
1. Edit source code in `src/`
2. Run tests from `tests/`
3. Update configuration in `config/`
4. Build Docker images with appropriate Dockerfile
5. Deploy using Docker Compose files
