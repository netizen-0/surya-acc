from client_session import client
import os
import logging
import importlib

# Logging setup
logging.basicConfig(format='[%(levelname) 5s/%(asctime)s] %(name)s: %(message)s',
                    level=logging.INFO)

# Load Plugins logic (Simple import for now)
# We will recursively import files from 'plugins' folder
def load_plugins():
    plugin_path = os.path.join(os.path.dirname(__file__), 'plugins')
    if not os.path.exists(plugin_path):
        os.makedirs(plugin_path)

    # Deterministic plugin import order avoids hard-to-reproduce handler conflicts.
    for file in sorted(os.listdir(plugin_path)):
        if not (file.endswith(".py") and not file.startswith("__")):
            continue
        module_name = f"plugins.{file[:-3]}"
        try:
            importlib.import_module(module_name)
            logging.info("Loaded plugin: %s", module_name)
        except Exception:
            # Keep booting, but surface full traceback for debugging.
            logging.exception("Failed to load plugin: %s", module_name)

# Start
print("Bot is starting...")
load_plugins() 

# We need to explicitly import plugins here if we want them to register events 
# OR ensure the load_plugins logic works by importing into sys.modules.
# For Telethon, importing the module is usually enough if the decorators are there.
# Let's ensure the 'plugins' package is importable.

if __name__ == '__main__':
    try:
        client.run_until_disconnected()
    except Exception as e:
        print(f"Error: {e}")
    finally:
        try:
            client.disconnect()
        except Exception:
            pass
