"""RTK 数据处理工具包的公共入口。

业务功能分别位于各子模块中；包顶层目前只公开版本号，避免导入
``rtk_project`` 时顺带加载 Matplotlib、Pandas 等较重的依赖。
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
