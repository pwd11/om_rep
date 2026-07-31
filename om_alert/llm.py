import os
import uuid
import requests

url = "http://10.60.8.165:32195/datacenter-aigcrobot/client-api/ai_redirect/deepseek_official_chatcmpl"

params = {
    "useriden": "charles.test",
    "reqid": uuid.uuid4().hex,
    "pwd": '1610',
    "project": "demo",
    "module": "chatest",
    "function": "makejoke",
    "real_request": "1",
}

payload = {
    "model": "deepseek-v4-flash",
    "messages": [
        {"role": "system", "content": "你是一个金融行业的专家"},
        {"role": "user", "content": "贵州燃气怎么样？"},
    ],
    "thinking": {"type": "enabled"},
    "reasoning_effort": "high",
}

response = requests.post(url, params=params, json=payload, timeout=60)
response.raise_for_status()

data = response.json()
print(data)
print(data.get("choices", [{}])[0].get("message", {}).get("content"))