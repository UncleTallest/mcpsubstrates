#!/usr/bin/env python3
"""
Quick test script for MCPSubstrates

Run this to verify the server starts and endpoints respond
"""

import requests
import time
import subprocess
import sys

def test_endpoints():
    """Test basic endpoints"""
    
    base_url = "http://localhost:8000"
    
    print("Testing MCPSubstrates endpoints...")
    print()
    
    # Test root
    print("Testing GET /")
    r = requests.get(f"{base_url}/")
    print(f"Status: {r.status_code}")
    print(f"Response: {r.json()}")
    print()
    
    # Test health
    print("Testing GET /health")
    r = requests.get(f"{base_url}/health")
    print(f"Status: {r.status_code}")
    print(f"Response: {r.json()}")
    print()
    
    # Test OAuth authorize
    print("Testing GET /oauth/authorize")
    r = requests.get(f"{base_url}/oauth/authorize", params={
        "client_id": "mcpsubstrates_client",
        "response_type": "code",
        "redirect_uri": "http://localhost:3000/callback"
    }, allow_redirects=False)
    print(f"Status: {r.status_code}")
    print(f"Location: {r.headers.get('location', 'N/A')}")
    print()
    
    print("✅ All basic endpoints responding!")

if __name__ == "__main__":
    test_endpoints()
