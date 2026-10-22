"""检测和下载共用的网络通道提示，只处理文本，不联网。"""
from urllib.parse import urlsplit
from .network_policy import NetworkChannel, CHANNEL_DIRECT, CHANNEL_SYSTEM_PROXY


def describe_channel(channel):
    """显示原始代理协议、地址与端口，不显示用户名、密码或转接端口。"""
    if channel.name == CHANNEL_DIRECT or not channel.proxy_url:
        return "直连（不使用代理）"
    try:
        parsed = urlsplit(channel.proxy_url)
        protocol = {'socks5h':'SOCKS5', 'socks5':'SOCKS5', 'socks4a':'SOCKS4a', 'socks4':'SOCKS4',
                    'http':'HTTP', 'https':'HTTPS'}.get(parsed.scheme.lower(), parsed.scheme.upper())
        host = parsed.hostname or '?'
        if ':' in host:
            host = '[' + host + ']'
        port = parsed.port
        address = f'{host}:{port}' if port is not None else host
    except ValueError:
        return f'{channel.label}（地址或端口无效）'
    prefix = '系统代理 / ' if channel.name == CHANNEL_SYSTEM_PROXY else ''
    return f'{prefix}{protocol} 代理（{address}）'


def attempt_message(action, channel):
    """在真正发起任务前描述本次使用的通道。"""
    if channel.name == CHANNEL_DIRECT or not channel.proxy_url:
        return f'正在直连{action}（不使用代理）。'
    return f'正在通过{describe_channel(channel)}{action}。'


def download_attempt_message(options, url):
    """从下载任务原始参数生成提示，不读取已转接的 aria2 参数。"""
    scheme = urlsplit(url).scheme
    proxy = options.get(scheme + '-proxy') or options.get('all-proxy', '')
    name = options.get('winbox-network-channel') or ('proxy' if proxy else CHANNEL_DIRECT)
    channel = NetworkChannel(name, '代理', proxy)
    return attempt_message('下载', channel)
