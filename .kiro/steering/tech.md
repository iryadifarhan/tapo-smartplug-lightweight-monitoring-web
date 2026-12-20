# Tech Stack

## Smart Plug Web Monitor

### Languages and Runtime
- **Python**: 3.12 (base image `python:3.12-slim`; natively supports aarch64 — no Rust toolchain needed for `cryptography`)
- **JavaScript**: ES6+ for frontend
- **HTML/CSS**: Standard web technologies

### Frameworks and Key Libraries
- **FastAPI**: Async web framework with automatic OpenAPI docs
- **Python-kasa**: TP-Link smart device communication library (uses KLAP protocol for Tapo P115)
- **Uvicorn**: ASGI server for FastAPI
- **Pydantic**: Data validation and settings management
- **python-dotenv**: Loads `.env` file for `TAPO_USERNAME` / `TAPO_PASSWORD` credentials
- **Chart.js**: Frontend charting library for power usage visualization
- **WebSocket**: Real-time JSON updates between frontend and backend

### Package Management
- **pip**: Python package manager with requirements.txt
- **Docker**: Containerization and dependency isolation

### Build System and Configuration
- **Single Dockerfile** (`python:3.12-slim`): Works for both aarch64 and x86_64; replaces the previous Alpine + ARM split
- **Docker Compose**: Service definition and deployment
- **`.env` file**: Supplies `TAPO_USERNAME` and `TAPO_PASSWORD` for python-kasa KLAP authentication; never committed to version control
- **YAML Configuration**: Application settings and smart plug definitions
- **Environment Variables**: Runtime configuration override (`.env` takes lowest priority; explicit `environment:` keys in Compose override it)

### Testing
- **pytest**: Python testing framework
- **pytest-asyncio**: Async test support
- **Mock**: For testing smart plug communication without physical devices
- **FastAPI TestClient**: API endpoint testing

### Development Tools
- **Black**: Python code formatter
- **isort**: Python import sorter
- **flake8**: Python linting
- **mypy**: Python static type checking
- **pre-commit**: Git hooks for code quality

### Common Commands

#### Development
```bash
# Set up virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
pip install -r requirements-dev.txt

# Copy and fill in credentials
cp .env.example .env
# Edit .env: set TAPO_USERNAME and TAPO_PASSWORD

# Run development server
uvicorn src.main:app --reload --host 0.0.0.0 --port 8080

# Run tests
pytest tests/
pytest tests/ -v  # Verbose output
pytest tests/ --cov=src  # With coverage

# Code quality
black src/ tests/
isort src/ tests/
flake8 src/ tests/
mypy src/
```

#### Docker
```bash
# Build (single Dockerfile, works for aarch64 and x86_64)
docker build -t smart-plug-monitor:latest .

# Run with Docker Compose (reads .env automatically)
docker-compose up -d
docker-compose logs -f
docker-compose down

# Test locally
docker run --env-file .env -p 8080:8080 smart-plug-monitor:latest
```

#### Deployment
```bash
# Deploy on ARM device (copy project + .env, then:)
docker-compose up -d

# Check status
docker-compose ps
docker-compose logs smart-plug-monitor

# Update deployment
docker-compose pull
docker-compose up -d --build
```
