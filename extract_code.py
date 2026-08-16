import os

def extract_code():
    output_file = "all_code.txt"
    # Directories to ignore to prevent extracting huge venvs or data
    ignore_dirs = {
        "clashscreen-env", "ml-env", ".git", "__pycache__", 
        "data", "test_files", "node_modules", ".vscode",
        ".system_generated", ".gemini"
    }
    
    # Extensions we care about
    valid_exts = {".py", ".html", ".js", ".css", ".md", ".json"}
    
    with open(output_file, "w", encoding="utf-8") as outfile:
        for root, dirs, files in os.walk("."):
            # Modify dirs in-place to skip ignored directories
            dirs[:] = [d for d in dirs if d not in ignore_dirs]
            
            for file in files:
                ext = os.path.splitext(file)[1].lower()
                if ext in valid_exts and file != output_file:
                    file_path = os.path.join(root, file)
                    outfile.write(f"\n{'='*80}\n")
                    outfile.write(f"FILE: {file_path}\n")
                    outfile.write(f"{'='*80}\n\n")
                    try:
                        with open(file_path, "r", encoding="utf-8") as infile:
                            outfile.write(infile.read())
                    except Exception as e:
                        outfile.write(f"[Error reading file: {e}]\n")
                        
    print(f"Successfully extracted all code to {output_file}")

if __name__ == "__main__":
    extract_code()
