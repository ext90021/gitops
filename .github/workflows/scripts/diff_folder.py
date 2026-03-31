#!/usr/bin/python3

import os
import argparse
import difflib

def find_files(folder):
    return {os.path.relpath(os.path.join(root, name), folder) 
            for root, _, files in os.walk(folder) for name in files}

def read_file_safe(file_path):
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            return f.readlines()
    except (FileNotFoundError, OSError):
        return []

def compare_folders(folder1, folder2, output_diff_file):
    all_files = find_files(folder1) | find_files(folder2)
    
    with open(output_diff_file, 'w', encoding='utf-8') as output:
        for file in sorted(all_files):
            file1_lines = read_file_safe(os.path.join(folder1, file))
            file2_lines = read_file_safe(os.path.join(folder2, file))
            
            diff = list(difflib.unified_diff(
                file1_lines, file2_lines,
                fromfile=os.path.join(folder1, file),
                tofile=os.path.join(folder2, file),
                lineterm=''
            ))
            
            if diff:
                output.write(''.join(diff))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--folder1", required=True, help="Initial ArgoCD application")
    parser.add_argument("--folder2", required=True, help="ArgoCD namespace")
    parser.add_argument("--output_diff", required=True, help="Output diff file")
    args = parser.parse_args()
    
    compare_folders(args.folder1, args.folder2, args.output_diff)

if __name__ == "__main__":
    main()
