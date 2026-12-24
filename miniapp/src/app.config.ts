export default defineAppConfig({
  pages: [
    'pages/home/index',
    'pages/library/index',
    'pages/statistics/index',
    'pages/word/index',
    'pages/session/index',
    'pages/settings/index',
    'pages/jobs/index',
  ],
  window: {
    navigationBarTitleText: 'Vast ABC',
    navigationBarTextStyle: 'black',
    navigationBarBackgroundColor: '#ffffff',
    backgroundColor: '#ffffff',
    backgroundTextStyle: 'dark',
  },
  tabBar: {
    color: '#60736c',
    selectedColor: '#177641',
    backgroundColor: '#ffffff',
    borderStyle: 'white',
    list: [
      {
        pagePath: 'pages/home/index',
        text: '首页',
        iconPath: 'assets/home.png',
        selectedIconPath: 'assets/home-on.png',
      },
      {
        pagePath: 'pages/library/index',
        text: '词库',
        iconPath: 'assets/library.png',
        selectedIconPath: 'assets/library-on.png',
      },
      {
        pagePath: 'pages/statistics/index',
        text: '统计',
        iconPath: 'assets/statistics.png',
        selectedIconPath: 'assets/statistics-on.png',
      },
    ],
  },
})
