_m_app = None


def get_app():
    global _m_app
    if _m_app is None:
        from application import Application
        def get_app_factory() -> Application:
            global _m_app
            if _m_app is None:
                m_app: Application = Application.instance()
                _m_app = m_app
            return _m_app

        _m_app = get_app_factory()
    return _m_app
