#!/usr/bin/python3
"""
ArgoCD Application Template Renderer
Generates Kubernetes manifests from ArgoCD applications using Helm templates.
"""

import os
import sys
import yaml
import subprocess
import argparse
from git import Repo, GitCommandError
from functools import reduce

def get_nested(data, *args):
    """Extract nested dictionary values safely."""
    return reduce(lambda d, key: d.get(key) if isinstance(d, dict) else None, args, data)

def clone_git_repo(repo_url, target_revision, clone_dir):
    """Clone git repository to local directory if not exists."""
    if not os.path.exists(clone_dir):
        try:
            Repo.clone_from(repo_url, clone_dir, branch=target_revision)
        except GitCommandError as e:
            raise RuntimeError(f"Git clone error: {e.stderr}") from e

def helm_template(repo_dir, source_path, release_name, namespace, values=None, valueFiles=None):
    """Generate Helm templates from chart directory."""
    chart_dir = os.path.join(repo_dir, source_path)
    command = ['helm', 'template', release_name, chart_dir, '--namespace', namespace]
    
    # Add values from inline values or value files
    if values:
        values_file = f"{chart_dir}/values-{release_name}.yaml"
        with open(values_file, 'w') as f:
            f.write(values)
        command.extend(['--values', values_file])
    elif valueFiles:
        for file in valueFiles:
            command.extend(['--values', f"{chart_dir}/{file}"])
    
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        return result.stdout
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"Helm template error: {e.stderr}") from e

def render_template(yaml_output, output_dir, branch=None):
    """Recursively render ArgoCD application templates to Kubernetes manifests."""
    if not yaml_output:
        return
        
    # Extract required fields from ArgoCD application spec
    required_fields = {
        'chart_name': get_nested(yaml_output, 'metadata', 'name'),
        'namespace': get_nested(yaml_output, 'metadata', 'namespace'),
        'repo_url': get_nested(yaml_output, 'spec', 'source', 'repoURL'),
        'path': get_nested(yaml_output, 'spec', 'source', 'path'),
        'target_revision': branch or get_nested(yaml_output, 'spec', 'source', 'targetRevision')
    }
    
    if not all(required_fields.values()):
        print(f"Missing required fields for {required_fields['chart_name'] or 'Unknown'}")
        return
    
    print(f"Render {required_fields['chart_name']}:{required_fields['target_revision']}")

    # Clone repository and generate Helm templates
    repo_name = required_fields['repo_url'].split('/')[-1].split('.')[0]
    clone_dir = os.path.join(os.getcwd(), 'clone', f"{repo_name}-{required_fields['target_revision'].replace('/', '-')}")
    clone_git_repo(required_fields['repo_url'], required_fields['target_revision'], clone_dir)

    values = get_nested(yaml_output, 'spec', 'source', 'helm', 'values')
    valueFiles = get_nested(yaml_output, 'spec', 'source', 'helm', 'valueFiles')
    helm_output = helm_template(clone_dir, required_fields['path'], required_fields['chart_name'], required_fields['namespace'], values, valueFiles)

    # Process each resource: recursively render Applications or save manifests
    for resource in yaml.load_all(helm_output, Loader=yaml.FullLoader):
        if not resource:
            continue
        if resource.get('kind') == 'Application':
            render_template(resource, output_dir)  # Recursive call for nested applications
        else:
            filename = f"{required_fields['chart_name']}-{get_nested(resource, 'metadata', 'name')}-{resource.get('kind')}.yaml"
            output_file = os.path.join(output_dir, filename)
            with open(output_file, 'w') as f:
                yaml.dump(resource, f, default_flow_style=False)
            print(f"--> Generated {output_file}")

def main():
    """Main entry point - fetch ArgoCD application and render templates."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-file", dest="from_file", required=True, help="ArgoCD root definition")
    parser.add_argument("--output_dir", required=True, help="Output directory")
    parser.add_argument("--branch", default='main', help="Target branch")
    args = parser.parse_args()

    # Fetch ArgoCD application from Kubernetes cluster
    with open(args.from_file, 'r' ) as f:
        app_yaml = yaml.safe_load(f.read())

    os.makedirs(args.output_dir, exist_ok=True)
    render_template(app_yaml, args.output_dir, args.branch)

if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)