#!/usr/bin/env python3
import os
import sys
import subprocess
import shutil

def setup_symlink():
    # Find the teg executable in the current Python environment
    teg_path = shutil.which('teg')
    
    if not teg_path:
        print("Error: 'teg' command not found. Make sure the package is installed.")
        sys.exit(1)
    
    # Create symlink in /usr/bin (requires sudo)
    target_path = '/usr/bin/teg'
    
    try:
        # Check if symlink already exists
        if os.path.exists(target_path):
            print(f"Warning: {target_path} already exists. Removing it...")
            subprocess.run(['sudo', 'rm', target_path], check=True)
        
        # Create the symlink
        subprocess.run(['sudo', 'ln', '-s', teg_path, target_path], check=True)
        print(f"Successfully created symlink: {teg_path} -> {target_path}")
    except subprocess.CalledProcessError as e:
        print(f"Error creating symlink: {e}")
        sys.exit(1)

if __name__ == '__main__':
    setup_symlink()
