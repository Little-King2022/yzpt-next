# 种子数据来源

- `districts.json`：按[数据模型](../../docs/data-model.md)的种子约定，从旧库只读提取 `dic_district` / `dic_district_town` 的六位行政区划代码与名称；排除 URL、坐标和业务数据。旧字典未标注生效日期，保留手工录入六位代码的能力，不宣称是最新行政区划。
- `sensors.json`：RGB 及 MS600 V2 标配六波段。MS600 V2 默认中心波长依据[厂家资料](https://www.yusense.com.cn/mobile/zhichi.php?cid=62&id=442title%3D)，可定制机型应新建传感器配置；只有影像波段数匹配时才附上传感器波段语义。
- 本目录不存放测试影像、真实试验田数据或模型权重；测试夹具在临时目录生成，模型与可选真实演示资源分别由对应目录管理。
