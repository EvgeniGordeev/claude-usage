MAKEFLAGS += --always-make

# Reinstall the `claude-usage` tool from this checkout (uv installs a copy,
# so changes here don't take effect until you run this again).
install:
	uv tool install --reinstall .

# Run the dashboard straight from the checkout; pass flags with ARGS, e.g.
#   make run ARGS="--port 8091 --no-browser"
run:
	python3 cli.py dashboard $(ARGS)
