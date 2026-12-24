DEST_SSH_HOST:="wheeljack"
DEST_SSH_PATH:="~/opt/ircawp/"
# The media-server is a separate project, expected beside this one
MEDIA_SERVER_PATH:="../media-server"

run:
	uv run -m app

media-server:
    cd {{MEDIA_SERVER_PATH}} && uv run -m app.main

media-server-build:
    cd {{MEDIA_SERVER_PATH}}/frontend && npm install && npm run build

media-server-dev:
    cd {{MEDIA_SERVER_PATH}}/frontend && npm run dev

aimee:
	uv run -m app --config ./config.aimee.yml

test:
	uv run -m pytest tests/ -v

test-cov:
	uv run -m pytest tests/ --cov=app --cov-report=html --cov-report=term

test-quick:
	uv run -m pytest tests/ -q

push-to-wheeljack:
    @echo "-----------------------------"
    @rsync -azr -v  \
        --exclude='__pycache__' \
        --exclude 'venv' \
        --exclude '.venv' \
        --exclude '.env' \
        --exclude='.git' \
        --exclude='.gitignore' \
        --exclude='htmlcov' \
        --exclude='.vscode' \
        --exclude='_archive' \
        --exclude='models' \
        --exclude='tmp' \
        --exclude='tests' \
        --exclude='data' \
        --exclude 'attic' \
        ./ {{DEST_SSH_HOST}}:{{DEST_SSH_PATH}}
    @echo "-----------------------------"
    @ssh {{DEST_SSH_HOST}} "~/bin/ircawp-ctl restart ircawp && ~/bin/ircawp-ctl restart aimee"
