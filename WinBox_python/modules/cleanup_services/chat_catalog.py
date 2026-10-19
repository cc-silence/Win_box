"""聊天软件清理白名单；可重建缓存与聊天媒体分开授权。"""
SIGNAL_PROCESSES = ('Signal.exe',)
SIMPLEX_PROCESSES = ('SimpleX.exe', 'simplex-chat.exe')


def chat_specs(spec):
    """缓存按类别选择；附件和贴纸默认不选，确认时必须展示删除后果。"""
    return (
        spec('signal_cache','Signal 普通缓存','',(),
             '仅清理可重建的界面、代码和图形缓存；保留聊天、附件、贴纸、设置和密钥。请先完全退出 Signal。',0,SIGNAL_PROCESSES),
        spec('signal_updates','Signal 更新包缓存','',(),
             '清理 7 天前的更新包缓存；保留已安装程序和聊天数据。Signal 或更新程序运行时跳过。',7,SIGNAL_PROCESSES+('Update.exe','SignalSetup.exe')),
        spec('signal_media','Signal 聊天附件','',(),
             '永久删除已发送及接收的图片、视频、语音、文件等附件，不限时间；保留文字、数据库、头像和草稿。默认不选。',0,SIGNAL_PROCESSES,False,
             warning='聊天附件将永久删除：保留文字聊天，但旧图片、视频、语音和文件将无法打开，不能保证重新下载或恢复。正在发送、接收的附件也可能中断。'),
        spec('signal_stickers','Signal 贴纸与表情','',(),
             '永久删除本地贴纸和表情文件；不删除聊天数据库，已安装贴纸可能需重新添加。默认不选。',0,SIGNAL_PROCESSES,False,
             warning='贴纸和表情本地文件将永久删除，旧消息中的贴纸及已安装贴纸包可能无法显示，需重新添加或下载。'),
        spec('simplex_cache','SimpleX 临时缓存','',(),
             '仅清理官方标准数据目录中 7 天前的 tmp 文件；保留聊天数据库和导出备份目录。请先完全退出 SimpleX。',7,SIMPLEX_PROCESSES,False),
        spec('simplex_media','SimpleX 聊天附件','',(),
             '永久删除标准目录中已发送及接收的图片、视频、语音和文件，不限时间；保留聊天数据库、密钥、设置和备份。默认不选。',0,SIMPLEX_PROCESSES,False,
             warning='聊天附件将永久删除：保留文字聊天，但旧图片、视频、语音和文件将无法打开，不能保证重新下载或恢复。请先确认所有附件已传送完成。'),
    )


def chat_rules(rule):
    """只定位具体子目录，不匹配数据根目录、数据库或账号配置。"""
    return {
        'signal_cache':tuple(rule('%AppData%/Signal/'+name,('*',),True) for name in
                             ('Cache','Code Cache','GPUCache','DawnGraphiteCache','DawnWebGPUCache','GrShaderCache','ShaderCache')),
        'signal_updates':(rule('%AppData%/Signal/update-cache',('*',),True),),
        'signal_media':(rule('%AppData%/Signal/attachments.noindex',('*',),True),),
        'signal_stickers':(rule('%AppData%/Signal/stickers.noindex',('*',),True),),
        'simplex_cache':(rule('%AppData%/SimpleX/tmp',('*',),True),),
        'simplex_media':(rule('%AppData%/SimpleX/simplex_v1_files',('*',),True),),
    }
